# AI Edge Vision Server 제품화 개발 계획서
## 기존 CCTV 인프라를 활용한 CPU 기반 AI 영상분석 Edge Server

- 문서 목적: 현재 별도 PC에서 구현된 AI 영상분석 기능을 상용 제품으로 발전시키기 위한 개발 기준과 실행 계획 수립
- 개발 방식: 작업공간의 `ai-edge-server` 검증 기반과 `onvision-main` 기존 제품 코드를 Phase 0에서 재분석한 뒤 기능별 모듈화, 단계적 통합, 시험 및 문서화를 수행
- 벤치마크 자료: `FWH100AI Manual v1.0`
- 문서 상태: 제품화 기준안 / 개발 실행계획 v2.3 정합본
- 작성 기준일: 2026-09-30

## 문서 체계 및 적용 우선순위

- 본 문서는 제품 배경, 경쟁제품 분석, 상세 설계 방향 및 장기 확장 전략을 설명한다.
- `AI_Edge_Vision_Server_Development_Scope_and_Plan_v2.md`를 개발 범위, 24주 일정, WBS, Acceptance Criteria 및 M1~M8 Gate의 실행 기준으로 사용한다.
- 두 문서의 내용이 충돌하면 승인된 개발 실행계획을 우선하며, 변경 시 두 문서를 같은 변경 건으로 함께 갱신한다.
- 1차 출시 필수범위와 Engineering MVP를 구분한다. MVP에서 단계적으로 구현하더라도 정식 출시 전에는 모든 Go/No-Go 기준을 충족해야 한다.

---

# 1. 프로젝트 개요

## 1.1 추진 배경

기존 IP Camera의 자체 AI 기능은 카메라 내부의 제한된 연산 자원, 제조사별 기능 차이, 모델 업데이트 제약 등으로 인해 현장 요구 수준의 AI 기능을 제공하기 어려운 경우가 있다.

현재 당사는 별도의 CPU 기반 PC에서 카메라 영상정보를 수신하여 자체 AI 판단을 수행하는 기능을 개발하였다.

제품화의 목적은 기존 CCTV를 교체하지 않고 기존 네트워크 및 NVR/VMS 구조를 최대한 유지하면서 별도의 AI Edge Server를 추가하여 필요한 AI 기능을 제공하는 것이다.

핵심 개념은 다음과 같다.

```text
기존 IP Camera
      │
      ├─────────────→ 기존 NVR / VMS
      │
      └─ RTSP / HTTP(S) MJPEG / ONVIF
              ↓
      ┌─────────────────────┐
      │ AI Edge Vision Server│
      │                     │
      │ Video Input         │
      │ AI Inference        │
      │ Event 판단          │
      │ Rule 적용           │
      │ 상태 Monitoring     │
      └──────────┬──────────┘
                 │
     ┌───────────┼───────────┐
     ↓           ↓           ↓
 Web UI       Event/API   Alarm/Relay
```

---

# 2. 제품의 기본 정의

## 2.1 제품 정의

> **기존 IP CCTV의 영상 스트림을 수신하여 별도의 CPU 기반 Edge Server에서 AI 분석을 수행하고, 분석 결과를 Event, Snapshot, Event Clip, Web UI, REST API, MQTT 및 Alarm 출력으로 제공하는 현장 설치형 영상 AI 플랫폼**

AI Overlay RTSP 출력은 1차 필수범위가 아니라 Release Candidate의 성능 여유와 고객 요구가 확인된 경우 포함하는 조건부 기능이다.

1차 제품의 AI 추론은 x86-64 Edge CPU에서 수행한다. GPU/NPU는 별도 SKU가 승인되기 전까지 필수 Runtime 또는 배포 의존성으로 사용하지 않는다.

제품명은 단순한 `AI Server`보다는 다음과 같은 명칭을 권장한다.

- AI Edge Vision Server
- CCTV AI Edge Server
- Edge AI Video Analytics Server

## 2.2 제품의 핵심 가치

1. 기존 CCTV를 교체하지 않는다.
2. 기존 NVR/VMS 운영을 최대한 유지한다.
3. 기존 비-AI CCTV에 AI 기능을 추가한다.
4. 카메라 제조사에 종속되지 않는 것을 목표로 한다.
5. AI 기능을 Plug-in 형태로 추가할 수 있도록 한다.
6. CPU 기반 Edge 장치에서 동작하도록 최적화한다.
7. 실시간 AI Event와 장비 상태정보를 동시에 관리한다.
8. 향후 중앙관리 및 APR 기반 운영 플랫폼으로 확장할 수 있도록 한다.

---

# 3. FWH100AI Manual 분석

> 이 장의 내용은 타사 `FWH100AI Manual v1.0`에서 직접 확인되는 사항과 그에 대한 제품화 관점의 해석을 구분하여 정리한다.

## 3.1 타사 제품에서 직접 확인되는 구조

매뉴얼에서 확인되는 기본 동작 흐름은 다음과 같다.

```text
IP Camera
    │
    │ 영상 Stream
    ↓
FWH100AI Box PC
    │
    ├─ Fire Detection
    ├─ Smoke Detection
    ├─ Web Monitoring
    └─ USB 경광등
```

확인된 주요 기능은 다음과 같다.

- 12V 5A 전원 사용
- LAN1에 Ethernet 연결
- PC 부팅 후 프로그램 자동 실행
- Web Browser 기반 관리
- 접속 방식: `http://AI Box PC IP:5000/`
- 초기 계정: `admin / admin`
- 최대 6채널 카메라 설정
- Camera View
- Camera Settings
- Camera Info
- Change Credentials
- 특정 Camera Model 선택
- Primary / Secondary Stream 선택
- Fire Confidence
- Smoke Confidence
- Alarm Sensitivity
- Re-Alarm Interval
- USB 경광등 연동
- 화재/연기 발생 시 화면 표시

## 3.2 설치 및 실행 방식

타사 제품은 다음과 같이 설치 흐름이 단순하다.

```text
전원 연결
   ↓
LAN 연결
   ↓
PC 부팅
   ↓
AI 프로그램 자동 실행
   ↓
Browser 접속
   ↓
Camera 설정
   ↓
Monitoring
```

이 방식은 산업현장의 Appliance 제품으로 적합하며 당사 제품에도 적용할 가치가 있다.

### 당사 적용 원칙

- PC에 직접 로그인하여 프로그램을 실행하지 않도록 한다.
- OS 부팅 후 AI 관련 Service가 자동 실행되어야 한다.
- 설정은 Web UI에서 수행한다.
- 현장 설치자는 Browser만으로 설치·점검할 수 있어야 한다.

---

# 4. 경쟁제품 분석 결과

## 4.1 장점

### 4.1.1 설치 단순성

전원, LAN 연결, 부팅, Web 접속의 흐름으로 구성되어 현장 적용이 쉽다.

### 4.1.2 Web 기반 관리

별도 Client Program 없이 Browser 기반으로 관리할 수 있다.

### 4.1.3 실시간 Camera View

설정된 Camera 영상을 Browser에서 실시간으로 확인할 수 있다.

### 4.1.4 Confidence 및 Alarm Sensitivity 분리

화재와 연기의 검출 기준값과 알람 발생 민감도를 분리하여 설정한다.

이는 AI Confidence와 실제 Alarm Rule을 구분한 구조로 볼 수 있다.

### 4.1.5 USB Alarm Device 연동

USB 경광등 LED 및 Sound를 제어한다.

## 4.2 한계 및 당사 차별화 가능 영역

### 4.2.1 특정 Camera 모델 종속

매뉴얼에서는 다음 카메라 모델을 선택하도록 되어 있다.

- FW8020IK
- FW8020K
- 3204
- 3170IP

따라서 범용 Camera 지원 측면에서는 제한적이다.

### 당사 방향

```text
ONVIF
  +
RTSP
  +
Generic RTSP URL
```

을 기본 지원 구조로 한다.

---

### 4.2.2 6채널 고정 구조

타사 제품은 6채널 입력 구조를 사용한다.

당사 제품은 처음부터 4채널, 8채널, 16채널 등으로 고정하기보다는 다음 요소를 Benchmark하여 실제 처리량을 결정한다.

```text
CPU 성능
×
Resolution
×
Input FPS
×
AI Model
×
AI Inference FPS
```

---

### 4.2.3 AI 기능 제한

타사 매뉴얼은 화재 및 연기 감지를 중심으로 구성되어 있다.

당사는 다음처럼 범용 AI Platform으로 확장한다.

```text
AI Edge Server
     │
     ├─ Object Detection
     ├─ Area Management
     ├─ Intrusion Detection
     ├─ Fire Detection
     ├─ Smoke Detection
     ├─ Safety Helmet
     ├─ Fall Detection
     ├─ Collision Prevention
     └─ Custom AI Model
```

---

### 4.2.4 Event History 부족

타사 매뉴얼에서는 실시간 Alarm UI는 확인되지만 상세 Event History, Snapshot, Event Clip, 검색 기능 등에 대한 설명은 확인되지 않는다.

당사에서는 Event 관리 기능을 제품 핵심 기능으로 구현한다.

---

### 4.2.5 보안 강화 필요

타사 제품은 초기 계정이 `admin / admin`이며 HTTP 방식으로 접속한다.

당사는 최소 다음을 기본 보안 요구사항으로 한다.

- 최초 로그인 시 비밀번호 변경
- HTTPS 지원
- Password Policy
- Session Timeout
- Admin / Operator 권한 분리
- Login Failure 제한
- Audit Log
- Camera Password 암호화 저장
- Backup / Restore
- Factory Reset

---

# 5. 중요한 제품 개념 정리

## 5.1 "AI 결과를 카메라에 되돌려 준다"는 표현

제품 설명에서는 다음 표현을 권장한다.

> 기존 IP 카메라의 영상 스트림을 AI Edge Server가 수신하여 AI 분석을 수행하고, 분석 결과를 영상 Overlay, Event, Metadata 또는 외부 인터페이스 형태로 기존 CCTV 시스템에 제공한다.

카메라 자체에 분석 결과를 직접 다시 입력하는 방식은 Camera 제조사 종속성이 발생할 수 있다.

따라서 당사 제품은 다음 출력 방식을 우선 고려한다.

1. Web UI
2. Annotated RTSP
3. MQTT Event
4. REST API
5. Webhook
6. Relay / Alarm
7. 향후 ONVIF Event / Metadata

---

# 6. 권장 전체 시스템 Architecture

```text
 Existing CCTV / IP Camera
 Camera A   Camera B   Camera C   Camera N
     │          │          │          │
     └──────────┴──────────┴──────────┘
                   │
       RTSP / HTTP(S) MJPEG / ONVIF
                   │
                   ▼
        ┌────────────────────────┐
        │   AI EDGE VISION SERVER│
        │                        │
        │ Camera Manager         │
        │ Stream Manager         │
        │ Decoder                │
        │ Frame Buffer           │
        │ AI Inference Engine    │
        │ ROI Manager            │
        │ Event Engine           │
        │ Rule Engine            │
        │ Event DB               │
        │ Device Health Monitor  │
        │ Web Management         │
        │ Watchdog               │
        └──────────┬─────────────┘
                   │
       ┌───────────┼───────────────┐
       │           │               │
       ▼           ▼               ▼
 Web Dashboard   VMS/NVR      External System
                     │
               RTSP / MQTT
               REST / Webhook
               Digital I/O
```

---

# 7. Software Architecture 권장안

## 7.1 주요 Module

```text
AI Edge Vision Server
│
├─ Camera Manager
├─ ONVIF Manager
├─ RTSP / MJPEG Stream Manager
├─ Decoder
├─ Frame Buffer
├─ AI Model Manager
├─ AI Inference Engine
├─ Tracking Engine
├─ ROI Manager
├─ Rule Engine
├─ Event Manager
├─ Event Recorder
├─ Event Database
├─ Overlay Renderer
├─ Annotated RTSP Output (조건부)
├─ Alarm Manager
├─ MQTT Client
├─ REST API
├─ Web Application
├─ Device Health Monitor
├─ Logging
├─ Watchdog
├─ License Manager
└─ Update Manager
```

## 7.2 Module 분리 원칙

현재 개발된 프로그램의 Camera 처리, AI Model, Event 처리, UI 기능이 하나의 코드 안에 결합되어 있다면 제품화 전에 분리한다.

특히 다음 세 영역은 독립 Module로 분리해야 한다.

```text
Camera / Stream
      ↓
AI Inference
      ↓
Event / Rule
```

AI Model이 교체되어도 Camera 처리 코드가 변경되지 않고, Camera 종류가 추가되어도 Event Engine이 변경되지 않는 구조를 목표로 한다.

---

# 8. Camera 및 Stream Manager

## 8.1 Camera 등록

권장 Camera 설정 항목:

| 항목 | 설명 |
|---|---|
| Camera ID | 내부 식별자 |
| Camera Name | 관리용 이름 |
| IP Address | Camera IP |
| ONVIF Port | 자동 또는 수동 |
| Username | Camera 계정 |
| Password | Camera 계정 |
| Main Stream | 고해상도 영상 |
| Sub Stream | AI 분석용 |
| RTSP URL | 자동 생성 또는 수동 |
| HTTP/HTTPS MJPEG URL | 수동 입력 |
| Stream Mode | Main / Sub |
| AI FPS | AI 처리 Frame Rate |
| Auto Reconnect | 연결복구 |
| Enabled | 사용 여부 |

## 8.2 Camera Discovery

가능하면 ONVIF Discovery 기능을 제공한다.

```text
[Camera Search]
      ↓
ONVIF Device Discovery
      ↓
Camera List
      ↓
Select
      ↓
ID / Password
      ↓
Profile 조회
      ↓
RTSP URL 생성
```

Generic RTSP URL 수동입력 기능도 반드시 지원한다.

HTTP/HTTPS Multipart MJPEG URL도 동일한 Camera 등록 화면과 Stream Adapter 계약으로 지원한다.

---

# 9. Stream 처리 전략

## 9.1 Input FPS와 AI FPS 분리

Camera가 30 FPS를 송출한다고 AI도 30 FPS 분석할 필요는 없다.

예:

```text
Camera Input : 30 FPS
Display      : 30 FPS
AI Inference : 5 FPS
```

이를 통해 CPU 부하를 크게 줄일 수 있다.

## 9.2 Main / Sub Stream 활용

- Display / Evidence: Main Stream
- AI Inference: Sub Stream

방식을 기본 고려한다.

예:

```text
Main Stream
1920 × 1080
      ↓
Display / Event Clip

Sub Stream
640 × 480
      ↓
AI Inference
```

실제 적용 여부는 Camera와 AI Model에 따른 Benchmark 후 결정한다.

---

# 10. AI Model Plug-in 구조

## 10.1 목적

새 AI 기능 추가 시 전체 프로그램을 수정하지 않도록 한다.

## 10.2 표준 Input

```text
AI Input
 ├─ Frame
 ├─ Camera ID
 ├─ Timestamp
 ├─ ROI
 └─ Model Configuration
```

## 10.3 표준 Output

```text
AI Output
 ├─ Class
 ├─ Confidence
 ├─ Bounding Box
 ├─ Track ID
 ├─ Event Type
 └─ Additional Metadata
```

## 10.4 AI 기능 범위

1차 출시는 개발 실행계획과 동일하게 다음 세 개의 기본 기능 Pipeline을 구현한다.

- ROI-PERSON-PPE: Person/Tracking과 안전모·안전화·안전벨트/하네스 상태 판정
- 작업자 쓰러짐: Person/Tracking, Fall Candidate 및 Pose/시간적 검증
- ROI-OBJECT: 기본 Person/Forklift/Car와 연결된 추가 객체탐지 Model의 Class를 사용한 진입·이탈·체류·Count Rule

기능과 Model은 1:1로 고정하지 않는다. PPE, Fall 및 Object 기능은 역할별로 복수 Model을 연결할 수 있고 Person/Object 검출과 Tracking 결과를 공유한다. 동일 Frame에서 같은 Model ID는 한 번만 실행한다. 추가 객체탐지 Model Package는 CPU Runtime, 입력·전처리, Label/Class Mapping 및 출력 Schema를 선언하고 ROI-OBJECT 기능에 연결하면 Camera/Stream Core 수정 없이 사용할 수 있어야 한다.

Fire/Smoke와 그 밖의 신규 AI 기능은 초기 기본 구현범위에서 제외하며 동일 Plug-in/Binding 구조와 별도 Model Gate를 통해 후속 추가한다.

---

# 11. ROI(Region of Interest)

제품에서 ROI 기능은 중요하다.

사용자는 영상 전체가 아니라 필요한 영역을 지정할 수 있어야 한다.

```text
┌─────────────────────────────┐
│                             │
│      AI 분석 제외 영역       │
│                             │
│   ┌─────────────────────┐   │
│   │   AI 감시 영역       │   │
│   │                     │   │
│   └─────────────────────┘   │
│                             │
└─────────────────────────────┘
```

활용 예:

- 도로 영역 차량 감지
- 출입구 사람 감지
- 위험구역 침입 감지
- 설비 주변 화재 감지
- 충돌 위험 영역 감지

향후 Polygon 기반 다중 ROI를 권장한다.

---

# 12. Confidence, Persistence, Rule Engine

타사 제품의 Fire/Smoke Confidence 및 Alarm Sensitivity 개념을 일반화한다.

## 12.1 권장 설정

```text
AI Confidence Threshold : 0.70
Detection Persistence   : 3 / 5 Frames
Alarm Hold Time         : 2 sec
Re-Alarm Interval       : 5 min
```

## 12.2 Rule 예

```text
Camera 01
   │
   ├─ ROI : Zone A
   ├─ AI : Person
   ├─ Confidence >= 0.70
   ├─ 5 Frame 중 3 Frame 이상 검출
   └─ Action
          ├─ Event 저장
          ├─ Web Alarm
          ├─ MQTT Publish
          └─ Relay ON
```

한 Frame에서 AI가 검출되었다고 즉시 Alarm을 발생시키는 것보다 Persistence 조건을 적용하여 오탐을 줄인다.

---

# 13. Event Engine

## 13.1 Event 데이터 구조

권장 Event 데이터:

| Field | 예 |
|---|---|
| Event ID | EV202609220001 |
| Timestamp | 2026-09-22 11:23:31 |
| Camera ID | CAM03 |
| Camera Name | Gate-03 |
| AI Model | Intrusion |
| Model Version | 1.3.0 |
| Event Type | Person Intrusion |
| Class | Person |
| Confidence | 0.94 |
| ROI | Zone-A |
| Track ID | 12 |
| Snapshot | 저장경로 |
| Event Clip | 저장경로 |
| Action | Alarm/MQTT |
| Acknowledged | Yes/No |
| Operator | 관리자 |
| Memo | 확인내용 |

## 13.2 Event History UI

```text
EVENT HISTORY

Time        Camera   Event       Confidence  Status
---------------------------------------------------
10:31:12    CAM01    Person      0.91        New
10:32:03    CAM03    Fire        0.83        Ack
10:33:22    CAM02    Intrusion   0.94        New

[Search] [Snapshot] [Video] [Acknowledge] [Export]
```

---

# 14. Event Recording

## 14.1 기본 개념

AI Edge Server는 전체 CCTV 영상을 장기간 저장하는 NVR 역할을 하지 않는다.

AI Event가 발생한 전후 구간만 저장하는 방식을 권장한다.

```text
Camera Stream
      ↓
Ring Buffer
      ↓
────────────────────────────────
 Pre Event 5 sec │ Event │ Post Event 10 sec
────────────────────────────────
                       ↓
                Event Clip 저장
```

## 14.2 권장 기본값

| 설정 | 기본값 | 권장 범위 |
|---|---:|---:|
| Pre-Event Recording | 5초 | 3~30초 |
| Post-Event Recording | 10초 | 5~60초 |
| Snapshot | Event 시점 | 설정 가능 |
| Event Clip | 저장 | ON/OFF |
| Max Clip | 정책 설정 | 현장별 |

## 14.3 연속 Event 처리

동일 Event가 연속 발생하면 여러 Clip으로 분할하지 않고 하나로 병합한다.

```text
First Event
     ↓
Recording 시작
     ↓
동일 Event 재발생
     ↓
Post Event Timer 연장
     ↓
마지막 Event 이후 일정시간
     ↓
Event Clip 종료
```

### 요구사항 문장

> AI 이벤트 발생 시 이벤트 이전 영상(Pre-Event)과 이벤트 종료 이후 영상(Post-Event)을 자동으로 결합하여 Event Clip으로 저장한다. 기본값은 Pre-Event 5초, Post-Event 10초로 하되 관리자가 설정할 수 있도록 한다. 동일 이벤트가 연속 발생할 경우 하나의 이벤트로 병합하고 마지막 이벤트 시점을 기준으로 Post-Event 녹화 시간을 연장한다.

---

# 15. AI Overlay 및 Video Output

## 15.1 Overlay

원본 영상에 다음 정보를 표시할 수 있도록 한다.

- Bounding Box
- Class
- Confidence
- Track ID
- ROI
- Event Status

```text
Original Video
      ↓
AI Inference
      ↓
Overlay Renderer
      ↓
Annotated Video
```

## 15.2 Annotated RTSP

가능하면 AI 결과가 적용된 영상을 별도 RTSP Stream으로 출력한다.

```text
Camera Original RTSP
        ↓
AI Edge Server
        ↓
AI Overlay RTSP
        ↓
Existing VMS / NVR
```

이 방식을 사용하면 기존 관제시스템이 AI Server 출력을 하나의 Camera Stream처럼 사용할 수 있다.

---

# 16. External Interface

제품 확장성을 위해 Interface를 표준화한다.

| Interface | 용도 |
|---|---|
| RTSP Input | Camera 영상 입력 |
| HTTP/HTTPS MJPEG | Camera 영상 입력 |
| ONVIF | Camera Discovery/Profile |
| Annotated RTSP Output | AI Overlay 영상, 조건부 범위 |
| MQTT | Event 및 Device 상태 |
| REST API | 외부 시스템 연동 |
| Webhook | Event 전달 |
| Digital Relay | 경광등/부저 |
| USB | 외부 Alarm Device |
| 향후 ONVIF Event | VMS 연동 |

---

# 17. MQTT Event 구조

향후 중앙관리 및 APR 연계를 고려하여 Event와 Device 상태 Topic을 분리하는 것이 좋다.

예시:

```text
ai-edge/{device_id}/event
ai-edge/{device_id}/camera/{camera_id}/status
ai-edge/{device_id}/system/status
ai-edge/{device_id}/model/status
```

Event Payload 예:

```json
{
  "device_id": "EDGE001",
  "camera_id": "CAM03",
  "event_type": "intrusion",
  "class": "person",
  "confidence": 0.94,
  "timestamp": "2026-09-22T11:23:31+09:00",
  "model": "intrusion-v1.3"
}
```

> 위 JSON은 당사 제품 설계를 위한 제안이며 타사 매뉴얼에 있는 내용은 아니다.

---

# 18. Device Health Monitoring

## 18.1 Camera 상태

- Online / Offline
- Input FPS
- Resolution
- Codec
- Stream Delay
- Last Frame Time
- Reconnect Count

## 18.2 AI 상태

- AI FPS
- Model Name
- Model Version
- Inference Time
- Queue Length
- Last Inference Time

## 18.3 Server 상태

- CPU Usage
- Memory Usage
- Disk Usage
- Temperature
- Network Usage
- Uptime
- AI Service Status
- Database Status
- MQTT Status

## 18.4 Dashboard 예

```text
AI EDGE VISION SERVER

Camera       Status    AI          AI FPS
-----------------------------------------
CAM-01       Online    Person      7.8
CAM-02       Online    Fire        8.1
CAM-03       Online    Intrusion   6.9
CAM-04       Online    Safety      8.4

CPU          38 %
Memory       42 %
Temperature  54 ℃
Network      Normal
Uptime       12d 08h

Recent Events
-----------------------------------------
10:24 CAM03 Intrusion 92 %
10:21 CAM01 Person    88 %
```

---

# 19. Watchdog 및 자동복구

24시간 운영을 전제로 다음 기능을 필수로 본다.

```text
Camera Disconnect
       ↓
Auto Reconnect

Decoder Error
       ↓
Decoder Restart

AI Process Error
       ↓
AI Service Restart

Application Error
       ↓
Watchdog Restart

Power Failure
       ↓
Power Recovery
       ↓
OS Boot
       ↓
AI Service Auto Start
```

모든 자동복구 이력은 Log로 기록한다.

권장 Log:

- Camera reconnect
- Stream failure
- Decoder restart
- AI Service restart
- Application restart
- PC reboot
- Configuration change
- User login
- Alarm activation

---

# 20. Security

## 20.1 필수 기능

- 최초 로그인 시 Password 변경
- HTTPS
- Password Complexity
- Session Timeout
- Admin / Operator Role
- Login Failure 제한
- Account Lockout
- Audit Log
- Password 암호화 저장
- Camera Credential 암호화 저장
- Backup / Restore
- Factory Reset

## 20.2 추가 검토 항목

- 방화벽 정책
- 사용하지 않는 Port 차단
- SSH/Remote Access 정책
- Software Update 검증
- Certificate 관리
- API Authentication
- MQTT Authentication/TLS

---

# 21. Web UI 구성

권장 Menu:

```text
Dashboard

Live View

Cameras
 ├─ Camera List
 ├─ Add Camera
 ├─ Camera Discovery
 └─ Camera Health

AI Functions
 ├─ Model
 ├─ ROI
 ├─ Confidence
 └─ Rules

Events
 ├─ Event List
 ├─ Snapshot
 ├─ Video Clip
 └─ Export

Devices
 ├─ Relay
 ├─ Alarm
 └─ USB Device

System
 ├─ Network
 ├─ Date / Time
 ├─ User
 ├─ Storage
 └─ Update

Maintenance
 ├─ Logs
 ├─ Health
 ├─ Backup
 ├─ Restore
 └─ Diagnostics
```

---

# 22. AI 기능별 License 구조

당사의 기능 단위 판매 전략을 제품 Architecture에 반영한다.

기본 구조:

```text
AI EDGE SERVER
   │
   ├─ CAM01
   │    ├─ Object Detection
   │    ├─ Area Management
   │    └─ Collision Prevention
   │
   ├─ CAM02
   │    ├─ Fire Detection
   │    └─ Smoke Detection
   │
   └─ CAM03
        └─ Intrusion Detection
```

License 관리 단위:

```text
Device
  ×
Camera
  ×
AI Function
```

즉 AI Model 파일의 존재 여부가 아니라 특정 Camera에서 어떤 AI 기능이 활성화되어 있는지를 기준으로 관리한다.

유지보수 계약 고객 및 데이터 제공 고객에 대한 Model Update 정책은 별도의 License/Service 정책으로 분리하여 구현할 수 있다.

---

# 23. CPU 기반 제품의 성능 최적화

## 23.1 주요 최적화 대상

- Sub Stream 활용
- Frame Sampling
- AI FPS 제한
- Decoder 효율
- Model 경량화
- Batch 여부
- Multi-thread / Multi-process
- Frame Queue 크기
- Drop Policy
- Dynamic Load Control

## 23.2 Frame Sampling 예

```text
Camera : 30 FPS
Display : 30 FPS
AI      : 5 FPS
```

AI 분석에 필요한 Frame만 추출하여 CPU 사용량을 제어한다.

---

# 24. 성능 Benchmark 계획

제품 채널 수를 마케팅 기준으로 먼저 정하지 않고 Benchmark 결과로 결정한다.

## 24.1 Test Matrix 예

| Camera | Resolution | Input FPS | AI FPS | AI 기능 | CPU | RAM | AI Latency |
|---:|---:|---:|---:|---|---:|---:|---:|
| 1 | 1080p | 30 | 5 | Object | 측정 | 측정 | 측정 |
| 4 | 1080p | 30 | 5 | Object | 측정 | 측정 | 측정 |
| 8 | 1080p | 30 | 5 | Object | 측정 | 측정 | 측정 |
| 8 | 640×480 | 15 | 5 | Object | 측정 | 측정 | 측정 |
| 4 | 1080p | 30 | 5 | Object+Area | 측정 | 측정 | 측정 |

## 24.2 주요 측정항목

- CPU Usage
- Memory Usage
- Temperature
- Input FPS
- Decode FPS
- AI FPS
- AI Inference Latency
- End-to-End Event Latency
- Frame Drop
- Network Usage
- Reconnect Time
- Event Save Time

---

# 25. 안정성 시험

제품 출시 전 다음 장기시험을 수행한다.

```text
24 Hour Test
    ↓
72 Hour Test
    ↓
7 Day Test
```

권장 평가 항목:

- Camera 연결 유지
- 자동 Reconnect
- Memory 증가 여부
- CPU 과부하 여부
- Temperature
- AI Service 안정성
- Event 누락
- Event 중복
- DB 증가
- Disk Full 대응
- Network Disconnect 복구
- Power Recovery
- Watchdog 동작

---

# 26. 제품 H/W 전략

## 26.1 1차 제품

현재 전략대로 1차는 S/W 중심으로 추진한다.

- 범용 PC 또는 Industrial PC 활용
- AI Software 설치
- 현장 Pilot
- CPU Benchmark
- Camera 호환성 확보

## 26.2 2차 제품

S/W가 충분히 안정화된 이후 전용 H/W 형태로 발전한다.

권장 H/W 요소:

- Fanless Industrial PC
- CPU 기반
- Dual LAN
- USB
- Digital I/O
- Auto Power Recovery
- Hardware Watchdog
- Wide Temperature
- SSD
- TPM 검토
- DIN Rail / Wall Mount 검토

---

# 27. 제품화 단계

개발 단계는 `AI_Edge_Vision_Server_Development_Scope_and_Plan_v2.md`의 Phase 및 Gate와 동일하게 운영한다. Security, Logging 및 Test는 특정 후반 단계에만 수행하지 않고 모든 Phase의 완료조건에 포함한다.

| 단계 | 목표 및 주요 작업 | 주요 산출물 | 종료 Gate |
|---|---|---|---|
| Phase 0. 현행 분석·요구 확정 | `ai-edge-server`와 `onvision-main`의 코드·모델·DB·UI·의존성·라이선스·H/W 사용량을 분석하고 재사용·통합 기준 확정 | Current Architecture, Gap Analysis, PRD, 기준 H/W 후보, Refactoring/Integration Plan | M1 범위·사양 승인 |
| Phase 1. Platform Foundation | 설정·Service 구조, RTSP/MJPEG/ONVIF, Main/Sub Stream, Camera별 Worker, Frame Broker, Logging, Health 및 자동 재연결 구현 | Stream Core, Camera 호환성 시험표 | M2 4채널 안정 Stream |
| Phase 2. AI·ROI·Rule | CPU Multi-model SDK, 공통 Person/Object 검출과 Tracking, PPE, Fall, Object 3개 기본 Pipeline, Polygon ROI, Persistence 및 Rule 구현 | AI SDK, 3개 기본 기능 Pipeline, Model Card 초안 | M3 기능별 End-to-End 시험 |
| Phase 3. Event·Storage·Web | Event DB, Snapshot, Pre/Post Clip, 검색·상태전이, Dashboard, Live View, 설정 UI 및 RBAC 구현 | Web MVP, Event DB, Storage 정책 | M4 End-to-End Event |
| Phase 4. Interface·Security | Versioned REST, MQTT, Webhook, Relay/USB Alarm, HTTPS, Credential 암호화, Audit, SBOM 및 취약점 점검 | API Spec, Security Test, 외부연동 결과 | M5 외부연동·보안 승인 |
| Phase 5. Reliability·Update | Watchdog, Auto Start/Recovery, Diagnostics, Backup/Restore, 서명된 오프라인 Update 및 Rollback 구현 | 설치·업데이트 Package, 복구시험 결과 | M6 장애복구시험 통과 |
| Phase 6. System Verification | 기준 H/W에서 4/8채널 Benchmark, 24/72시간·7일 Endurance, AI 정확도 및 Fault Injection 검증 | Benchmark, Validation Report, RC1 | M7 Pilot 승인 |
| Phase 7. Field Pilot·Release | 30일 현장 Pilot, 결함 수정, 호환성 목록·문서·교육·출시심사 완료 | RC2, Manuals, Release Note | M8 Go/No-Go |

Annotated RTSP, H.265 전체 Profile, 다국어 UI 및 특정 VMS 전용 Adapter는 조건부 범위이며 M1 또는 Release Candidate 성능 검토를 통해 포함 여부를 승인한다.

---

# 28. 전체 일정안

기존 자산을 재사용할 수 있고 권장 인력이 병렬 투입된다는 전제로 전체 기간을 24주로 계획한다. Phase 간 중첩은 허용하되 Interface와 데이터 구조는 선행 승인 후 개발하며, Phase 0 결과에 따라 범위·인력·일정을 M1에서 재승인한다.

| 단계 | 기간 | 주요 목표 | Gate |
|---|---:|---|---|
| Phase 0 | 1~2주 | 현행 분석·요구 및 기준 사양 확정 | M1 |
| Phase 1 | 3~6주 | Camera/Stream Platform | M2 |
| Phase 2 | 5~9주 | AI·ROI·Tracking·Rule | M3 |
| Phase 3 | 7~12주 | Event·Storage·Web·RBAC | M4 |
| Phase 4 | 10~15주 | REST·MQTT·Alarm·Security | M5 |
| Phase 5 | 13~17주 | Reliability·Backup·Update/Rollback | M6 |
| Phase 6 | 16~20주 | Benchmark·Endurance·System Verification | M7 |
| Phase 7 | 21~24주 | 30일 Pilot·Release | M8 |

운영 단위는 2주 Sprint, 주간 Risk Review 및 Phase 종료 Demo로 한다. 평균 투입 인력이 4명 미만이거나 기존 자산 재사용이 불가능하면 범위를 축소하거나 일정을 재산정한다.

---

# 29. WBS

WBS ID와 완료 기준은 개발 실행계획과 동일하게 사용한다.

| ID | 작업 | 우선도 | 완료 기준 |
|---|---|---|---|
| W01 | 기존 코드·모델·의존성 분석 | P0 | Current Architecture 승인 |
| W02 | 기준 H/W/OS 결정 | P0 | 재현 가능한 기준환경 확보 |
| W03 | Camera/Stream Worker 분리 | P0 | Camera 장애 격리시험 통과 |
| W04 | RTSP/MJPEG 수신·재연결 | P0 | 안정성 NFR 통과 |
| W05 | ONVIF Discovery/Profile | P0 | 3개 이상 제조사 등록시험 |
| W06 | Frame Broker·Sampling | P0 | FPS·Drop Metric 제공 |
| W07 | AI Plug-in SDK | P0 | Core 수정 없이 모델 교체 |
| W08 | Model Package/Version | P0 | 설치·검증·Rollback 성공 |
| W09 | ROI/Tracking/Persistence | P0 | Unit/Scenario Test 통과 |
| W09-1 | ROI-PERSON-PPE Pipeline | P0 | PPE 상태·Unknown·지속 Rule 시험 통과 |
| W09-2 | 작업자 쓰러짐 Pipeline | P0 | 상태전이·확정지연 시험 통과 |
| W09-3 | ROI-OBJECT Pipeline | P0 | 기본 및 추가 Object Model/Class와 ROI Rule 시험 통과 |
| W09-4 | 기능별 1:N Model Binding | P0 | PPE/Fall/Object별 복수 Model 연결·교체 시험 통과 |
| W09-5 | 공통 추론결과 공유 | P0 | AI-01/02/03의 동일 Model 중복실행 제거 확인 |
| W10 | Rule/Event Engine | P0 | 중복·재알람 시험 통과 |
| W11 | Event DB/Search | P0 | 검색·상태변경·Migration 시험 통과 |
| W12 | Snapshot/Event Clip | P0 | Pre/Post·병합·실패시험 통과 |
| W13 | Web Dashboard/Live View | P0 | 지원 Browser 시험 통과 |
| W14 | RBAC/Audit | P0 | 보안 NFR 통과 |
| W15 | REST API/OpenAPI | P0 | Contract Test 통과 |
| W16 | MQTT/Webhook | P1 | 재연결·재전송 시험 통과 |
| W17 | Relay/USB Alarm | P0 | 장치 연결·실패시험 통과 |
| W18 | Health/Metric/Diagnostics | P0 | 진단 Package 생성 가능 |
| W19 | Watchdog/Auto Recovery | P0 | Fault Injection 시험 통과 |
| W20 | Backup/Restore | P0 | 실제 복원 시험 통과 |
| W21 | Signed Update/Rollback | P0 | 실패 복구시험 통과 |
| W22 | SBOM/OSS/Vulnerability | P0 | 출시 Checklist 통과 |
| W23 | Benchmark/Endurance | P0 | NFR 결과 보고서 승인 |
| W24 | AI Validation/Pilot | P0 | 모델별 승인 목표 달성 |
| W25 | 설치·운영·API 문서 | P0 | 현장 설치 Dry Run 통과 |

Central Management, APR Integration 및 대규모 원격 OTA는 1차 출시 제외범위로 별도 로드맵과 WBS에서 관리한다.

---

# 30. Engineering MVP와 1차 출시 범위

Engineering MVP는 조기 통합검증을 위한 중간 산출물이며 정식 출시 범위를 축소하는 기준이 아니다.

## Engineering MVP 완료 기준

- H.264 RTSP 또는 HTTP/HTTPS MJPEG Camera 등록·삭제, Stream 수신 및 Auto Reconnect
- Camera별 Worker, Frame Queue, AI FPS 제어 및 Health Metric
- AI Plug-in 계약과 최소 1개 실제 Model의 End-to-End 실행
- Polygon ROI, Confidence, Persistence 및 기본 Rule
- Event DB, Snapshot, Dashboard와 Live View
- 자동시험과 재현 가능한 설치·실행 절차

## 1차 정식 출시 전 필수 추가 항목

- ONVIF Discovery/Profile 및 승인 Camera 호환성
- CPU 기반 PPE, Fall, Object 3개 기본 기능 Pipeline과 Model Gate
- 기능별 복수 Model 연결 및 추가 Object Model Package 연결시험
- Pre/Post Event Clip, 저장공간 보호, Event 검색·상태·처리이력
- HTTPS Web UI, Admin/Operator/Viewer RBAC, Credential 암호화 및 Audit
- Versioned REST API, MQTT 및 승인된 Relay/USB Alarm 장치
- Watchdog, Auto Start/Recovery, Backup/Restore 및 Signed Update/Rollback
- SBOM·OSS 고지·취약점 점검, 7일 Endurance 및 30일 Pilot
- 설치·관리·API·장애대응 문서와 M8 Go/No-Go 승인

## 조건부 또는 후속 범위

- Annotated RTSP와 H.265 전체 Profile
- 다국어 UI 및 특정 VMS 전용 Adapter
- Central Management, APR Integration 및 대규모 Remote Model/Software 배포
- 16채널 이상 보증, Cloud SaaS 및 모바일 전용 App

---

# 31. Pilot 계획

M7 승인 후 실제 납품 대상과 유사한 현장에서 30일 Pilot을 수행한다. Pilot 장소, Camera 구성, 주·야간 조건, 정답 수집 방식 및 AI 합격 기준은 M1에서 확정한다. 일반 건물/학교, 제조공장 및 실외 CCTV는 후속 호환성 확대 후보이며 1차 출시 Gate를 여러 현장 Pilot 완료로 오해하지 않는다.

Pilot 평가 항목:

- Camera 호환성
- 설치 편의성
- AI 정확도
- 오탐/미탐
- Event Latency
- Network 장애
- Camera 재연결
- CPU Usage
- Memory
- Temperature
- 장시간 운영
- Event 확인 편의성
- 유지보수 편의성

---

# 32. 제품 문서 체계

제품 출시 시 하나의 Manual로 모든 내용을 처리하기보다는 다음과 같이 분리한다.

## 32.1 Quick Installation Guide

- 제품 소개
- 구성품
- 전원 연결
- LAN 연결
- 초기 IP
- Web 접속
- Camera 등록
- AI 기능 활성화
- Live View
- 기본 Alarm

## 32.2 Administrator Manual

- Camera
- Network
- AI Model
- ROI
- Rule
- Event
- User
- Security
- Storage
- Backup
- Update
- Diagnostics
- Log

## 32.3 API / Integration Manual

- REST API
- MQTT
- Webhook
- RTSP
- Event Schema
- Authentication
- External Alarm
- VMS Integration

## 32.4 Product Specification

- CPU
- RAM
- Storage
- Network
- Power
- Operating Temperature
- Supported Camera
- Codec
- Resolution
- Channel
- AI FPS
- Interfaces

## 32.5 Test & Validation Report

- 성능시험
- 안정성시험
- Camera 호환성
- AI 성능
- 장애복구
- 장기운전

---

# 33. Codex 프로젝트 전환 권장 구조

Codex에서 기능별로 독립적으로 개발/검토하기 위해 다음 Directory 구조를 권장한다.

```text
ai-edge-server/
│
├─ README.md
├─ PRODUCT_REQUIREMENTS.md
├─ ARCHITECTURE.md
├─ ROADMAP.md
├─ CHANGELOG.md
│
├─ docs/
│  ├─ competitor/
│  │  └─ FWH100AI_review.md
│  ├─ requirements/
│  ├─ architecture/
│  ├─ api/
│  ├─ test/
│  └─ manual/
│
├─ src/
│  ├─ camera/
│  ├─ stream/
│  ├─ decoder/
│  ├─ inference/
│  ├─ models/
│  ├─ roi/
│  ├─ rules/
│  ├─ events/
│  ├─ recording/
│  ├─ overlay/
│  ├─ api/
│  ├─ mqtt/
│  ├─ health/
│  ├─ watchdog/
│  ├─ licensing/
│  └─ common/
│
├─ web/
│  ├─ frontend/
│  └─ backend/
│
├─ config/
│
├─ data/
│  ├─ events/
│  ├─ snapshots/
│  └─ clips/
│
├─ models/
│
├─ scripts/
│
└─ tests/
   ├─ unit/
   ├─ integration/
   ├─ performance/
   └─ endurance/
```

---

# 34. Codex 작업 원칙

Codex에 프로젝트를 맡길 때 다음 기준을 유지한다.

## 34.1 기존 기능을 먼저 보존

1. 현재 Source 실행 확인
2. Current Behavior 문서화
3. 기존 AI 결과 확인
4. Test Case 생성
5. 이후 Refactoring

기존 기능 확인 없이 전체 구조를 한 번에 다시 작성하지 않는다.

## 34.2 단계적 Refactoring

```text
Current Program
      ↓
Camera Layer 분리
      ↓
AI Layer 분리
      ↓
Event Layer 분리
      ↓
Web/API 분리
      ↓
Product Platform
```

## 34.3 모든 기능은 Acceptance Criteria와 함께 구현

예:

```text
Feature: Camera Auto Reconnect

Given:
  Camera가 정상 연결되어 있음

When:
  Network cable이 disconnect 됨

Then:
  Camera status가 Offline으로 변경

When:
  Network가 복구됨

Then:
  설정된 시간 이내 자동 재연결
  Stream 재생 정상
  AI Inference 자동 재개
  Reconnect Log 저장
```

---

# 35. Codex 초기 작업 지시 순서

Codex에서 프로젝트를 시작할 때 다음 순서가 적절하다.

## Step 1. Repository 전체 분석

요청 예:

```text
현재 repository 전체를 분석하라.

목적은 현재 AI Camera 프로그램을
상용 AI Edge Vision Server로 제품화하는 것이다.

먼저 코드를 수정하지 말고 다음을 작성하라.

1. 전체 directory 및 주요 file 역할
2. 프로그램 시작점
3. Camera 연결 구조
4. RTSP 처리 구조
5. AI inference 구조
6. Thread/process 구조
7. UI 구조
8. 설정 저장 방식
9. Event 처리 방식
10. Logging 방식
11. 외부 library
12. 현재 구조의 제품화 위험요소
13. 우선 Refactoring 대상

결과는 docs/CURRENT_ARCHITECTURE.md에 작성한다.
```

## Step 2. Gap Analysis

```text
PRODUCT_REQUIREMENTS.md와 CURRENT_ARCHITECTURE.md를 비교하여
현재 구현과 목표 제품 사이의 Gap을 분석하라.

각 항목을 다음으로 구분한다.

- Already implemented
- Partially implemented
- Not implemented
- Requires refactoring
- Unknown / needs verification

docs/GAP_ANALYSIS.md로 작성한다.
```

## Step 3. Refactoring Plan

```text
기존 동작을 유지하면서
Camera/Stream, AI Inference, Event/Rule의 결합도를 낮추는
단계별 Refactoring Plan을 작성하라.

대규모 rewrite는 금지한다.
각 단계별 수정 file, 영향범위, test 방법을 명시한다.
```

---

# 36. 개발 완료 판단의 핵심 기준

1차 제품화 성공 여부는 다음 세 가지 질문으로 판단한다.

## 36.1 Camera 범용성

> 서로 다른 제조사의 IP Camera를 RTSP·HTTP/HTTPS MJPEG·ONVIF 기반으로 안정적으로 연결할 수 있는가?

## 36.2 운영 안정성

> 24시간 운영 중 Camera, Network, AI Process 장애가 발생하더라도 자동으로 복구되는가?

## 36.3 AI 확장성

> 새로운 AI 기능을 추가할 때 Camera/Stream Platform을 다시 개발하지 않아도 되는가?

이 세 가지 조건이 충족되어야 현재 프로그램이 단순 AI 응용프로그램에서 상용 AI Edge Platform으로 발전했다고 볼 수 있다.

---

# 37. 향후 중앙관리 및 APR 확장

1차 제품에는 중앙 APR 기능을 직접 포함시키기보다 상태정보를 표준화하여 향후 연동할 수 있도록 준비한다.

```text
AI Edge Server
     │
     ├─ AI Event
     ├─ CPU Usage
     ├─ Memory Usage
     ├─ Temperature
     ├─ Camera Status
     ├─ FPS
     ├─ Network Delay
     ├─ Model Version
     └─ Error / Recovery
             │
             ▼
         MQTT / API
             │
             ▼
     Central Management
             │
             ▼
        APR / Policy
```

장기적으로 다음 기능으로 확대할 수 있다.

- 다수 AI Edge Server 중앙관리
- Device 상태수집
- Camera 상태수집
- AI Model Version 관리
- Model Remote Deployment
- Device Configuration
- Fault Detection
- Policy Recommendation
- Software Update
- Model Rollback

---

# 38. 제품화 최종 방향

경쟁제품의 장점은 참고하되 동일한 구조로 제한하지 않는다.

경쟁제품의 기본 형태:

```text
Camera
  ↓
AI Box
  ↓
Fire / Smoke
  ↓
Web Alarm / USB Alarm
```

당사 1차 출시 목표:

```text
Any IP Camera
       ↓
AI Edge Vision Server
       ↓
Pluggable AI Functions
       ↓
Event / Rule Engine
       ↓
┌────────┬────────┬────────┬────────┐
Web UI   Snapshot/Clip   MQTT/REST   Relay
       ↓
Existing CCTV / Industrial System
```

Annotated RTSP는 조건부 기능이며, Central Management와 APR은 1차 출시 이후 확장 방향이다.

당사 제품의 차별화 핵심은 다음과 같다.

- Existing CCTV Infrastructure 유지
- Camera Vendor Independent
- CPU Edge AI
- AI Function Plug-in
- ROI / Rule
- Event History
- Event Clip
- Device Health
- Self Recovery
- External API
- Function-based Licensing
- Central Management 확장
- APR 연계 가능 구조

---

# 39. 개발 착수 우선순위

개발 우선순위는 24주 실행계획의 Phase 및 Gate와 동일하게 관리한다.

```text
두 코드베이스·모델·라이선스 분석 및 M1 승인
      ↓
Camera / Stream Platform과 M2
      ↓
3개 기본 AI Pipeline·복수 Model Binding·ROI·Rule과 M3
      ↓
Event·Storage·Web·RBAC과 M4
      ↓
외부연동·Security와 M5
      ↓
Reliability·Backup·Update와 M6
      ↓
System Verification과 M7
      ↓
30일 Field Pilot
      ↓
M8 Go/No-Go 및 Product Release
```

Phase는 일정상 중첩할 수 있으나 Gate의 선행조건은 생략하지 않는다. Security, Logging 및 Test는 전 Phase에 적용한다.

---

# 40. 최종 제품화 원칙

> **AI 정확도만 높은 프로그램을 만드는 것이 아니라, 기존 CCTV 현장에 설치할 수 있고 24시간 안정적으로 동작하며 신규 AI 기능을 지속적으로 추가할 수 있는 제품을 만든다.**

제품 개발 시 모든 의사결정은 다음 네 가지 기준으로 판단한다.

1. **Compatibility**  
   기존 Camera 및 CCTV 시스템과 호환되는가?

2. **Reliability**  
   장시간 운영 및 장애복구가 가능한가?

3. **Extensibility**  
   AI 기능과 외부 Interface를 쉽게 추가할 수 있는가?

4. **Maintainability**  
   현장 및 원격 유지보수가 가능한가?

---

# Appendix A. FWH100AI Manual에서 직접 확인된 주요 사항

| 항목 | 확인 내용 |
|---|---|
| Power | 12V 5A |
| Network | LAN1 Ethernet |
| Start | PC Boot 후 자동 실행 |
| Management | Web Browser |
| Web Port | 5000 |
| Initial ID | admin |
| Initial PW | admin |
| Camera Channels | 6 |
| Camera Models | FW8020IK, FW8020K, 3204, 3170IP |
| Stream | Primary 1920×1080 / Secondary 640×480 |
| AI | Fire / Smoke |
| AI Parameter | Fire Confidence / Smoke Confidence |
| Alarm Parameter | Sensitivity 1~10 |
| Re-Alarm | 1분 단위, 기본 5분 |
| Live View | 지원 |
| Connection Status | 연결 실패 표시 |
| Fire UI | Red Blink |
| Smoke UI | Blue Blink |
| Alarm Device | USB 경광등 |
| Credential Change | 지원 |
| 장시간 동작 | 발열 가능성 안내 |
| 환경 영향 | 설치 환경에 따라 감지 성능 변화 가능 |

---

# Appendix B. Source와 당사 제안의 구분

## Source Manual에 직접 확인된 사항

- 12V 5A 전원
- LAN1 연결
- 부팅 후 자동 실행
- Web Port 5000
- admin/admin 초기 계정
- 6 Camera Channel
- 특정 Camera Model
- Primary / Secondary Stream
- Fire/Smoke Confidence
- Alarm Sensitivity
- Re-Alarm Interval
- Camera View
- Camera Info
- Credential Change
- USB 경광등
- Fire/Smoke UI Alarm

## 당사 제품화를 위해 추가 제안한 사항

- ONVIF 자동검색
- Generic RTSP
- Camera Vendor Independent
- AI Plug-in
- ROI
- Persistence
- Rule Engine
- Event DB
- Event History
- Pre/Post Event Recording
- Snapshot
- AI Overlay RTSP(조건부)
- MQTT
- REST API
- Webhook
- Device Health
- Watchdog
- Auto Recovery
- HTTPS
- RBAC
- Audit Log
- License Manager
- Signed Offline Update/Rollback(1차 필수)
- Remote Update(후속)
- Central Management(후속)
- APR 연계(후속)

---

# Appendix C. Codex 시작 시 우선 생성할 문서

Codex Repository에 다음 문서를 먼저 유지하는 것을 권장한다.

```text
README.md
PRODUCT_REQUIREMENTS.md
CURRENT_ARCHITECTURE.md
GAP_ANALYSIS.md
ARCHITECTURE.md
ROADMAP.md
TEST_PLAN.md
API_SPEC.md
CHANGELOG.md
```

이 문서는 제품 배경과 방향을 설명하는 제품화 기준문서로 사용하고, 개발 범위·일정·WBS·Gate는 `AI_Edge_Vision_Server_Development_Scope_and_Plan_v2.md`를 실행 기준으로 사용한다.

향후 구현 중 변경사항이 발생하면 Source Code만 수정하지 말고
두 상위 문서와 `PRODUCT_REQUIREMENTS.md`, `ARCHITECTURE.md`, `ROADMAP.md`, `TEST_PLAN.md`, `CHANGELOG.md`를 함께 갱신하는 것을 원칙으로 한다.
