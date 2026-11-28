# AI Edge Vision Server 제품 개발 범위 및 실행 계획서

> **대체 공지:** 2026-10-19부터 1차 출시 범위·일정·Gate는 `AI_Edge_Vision_Server_4CH_Development_Plan_v3.md`의 최대 4채널 기준을 따른다. 본 v2.3 문서는 이전 범위와 의사결정 이력 보존용이다.

## 문서 정보

| 항목 | 내용 |
|---|---|
| 문서 목적 | 기존 CPU 기반 AI 영상분석 프로그램을 설치·운영·유지보수가 가능한 상용 Edge Appliance 제품으로 전환하기 위한 개발 범위와 실행 기준 정의 |
| 적용 제품 | 기존 IP CCTV 연동형 AI Edge Vision Server |
| 문서 성격 | 개발 착수, 견적, 일정 관리, 시험 및 출시 승인 기준서 |
| 기준일 | 2026-09-30 |
| 버전 | Draft v2.3 |
| 전제 | 작업공간의 `ai-edge-server` 검증 기반과 `onvision-main` 기존 제품 코드를 모두 기존 자산으로 간주하며, 재사용·통합 범위와 성능 수준은 Phase 0에서 확인 |

## 문서 체계 및 정합성 기준

- 본 문서는 개발 범위, 일정, WBS, Acceptance Criteria 및 M1~M8 Gate의 기준 문서다.
- `AI_Edge_Vision_Server_Productization_Plan.md`는 제품 배경, 경쟁제품 분석, 상세 설계 방향 및 장기 확장 전략을 설명하는 상위 제품화 참고 문서다.
- 두 문서의 1차 출시 범위, 단계, 일정 또는 완료 기준이 충돌할 경우 본 문서의 승인된 기준을 우선 적용한다.
- 범위 변경은 두 문서를 동시에 갱신하고 변경 사유, 일정 및 비용 영향을 Gate에서 승인한다.

---

# 1. 개발 목표

기존 IP 카메라와 NVR/VMS 인프라를 유지하면서 별도의 Edge Server가 RTSP 또는 HTTP/HTTPS MJPEG 영상을 수신하고 AI 분석, 이벤트 판단, 증거 저장 및 외부 연동을 수행하도록 제품화한다.

제품화 완료는 단순히 AI 모델이 실행되는 상태가 아니라 다음 조건을 모두 충족한 상태를 의미한다.

1. 서로 다른 제조사의 IP 카메라를 표준 방식으로 연결할 수 있다.
2. 카메라·네트워크·프로세스 장애 발생 후 자동으로 복구된다.
3. AI 검출 결과를 규칙 기반 이벤트로 변환하고 증거를 저장한다.
4. 현장 설치자와 운영자가 Web UI만으로 설정·점검할 수 있다.
5. 신규 AI 모델을 Core Stream 코드 변경 없이 추가할 수 있다.
6. 보안 업데이트, 백업·복구 및 장애 진단이 가능하다.
7. 정의된 성능·AI 정확도·안정성 시험을 통과한다.

---

# 2. 제품 범위

## 2.1 1차 출시 제품 정의

> 기존 IP 카메라의 RTSP 또는 HTTP/HTTPS MJPEG 영상을 수신하여 CPU 기반으로 AI 분석을 수행하고, 검출 결과를 Event, Snapshot, Event Clip, Web UI, REST API, MQTT 및 Alarm 출력으로 제공하는 현장 설치형 영상분석 서버

## 2.2 1차 출시 AI 기능

1차 제품은 다음 세 가지 AI 기능 파이프라인을 기본 구현 범위로 한다.

| ID | 기능명 | 표준 처리 순서 | 주요 검출·판단 대상 |
|---|---|---|---|
| AI-01 | ROI-PERSON-PPE | ROI → Person → Tracking → 신체부위 ROI → PPE → Rule | 안전모, 안전화, 안전벨트·하네스 등 착용 상태 |
| AI-02 | 작업자 쓰러짐 | ROI/Frame → Person → Tracking → Fall Candidate → Pose/Temporal Verification → Rule | Falling, Lying, 장시간 쓰러짐 |
| AI-03 | ROI-OBJECT | ROI → 하나 이상 Object Model → Class Mapping → Tracking → Rule | 기본 Person/Forklift/Car 및 추가 Model의 승인 Class |

기능 Pipeline과 Model 파일은 1:1 관계가 아니다. 각 기능은 역할별로 하나 이상의 Model을 연결할 수 있고, 동일 Model은 여러 기능이 공유할 수 있다. 예를 들어 PPE는 Person Detector와 PPE Detector를 함께 사용하고, Fall은 Person Detector와 Pose/Temporal Model을 함께 사용할 수 있다. 같은 Frame에서 동일 Model ID가 여러 기능에 필요하면 한 번만 실행하고 결과를 공유한다.

```text
Camera Frame
     ↓
Configured ROI Manager
     ├─ PPE ROI ───────→ Shared Person/Object Detector ─→ PPE Model
     ├─ Fall ROI ──────→ Shared Person/Object Detector ─→ Pose/Temporal Model
     └─ Object ROI ────→ Base Object Model + Site-specific Object Model(s)
                              │
                    Class Mapping + Shared Tracking
```

### AI-01. ROI-PERSON-PPE

- 설정된 PPE 검사 ROI 안에서 Person을 검출한다.
- Person별 Track ID를 생성하고 머리·상체·허리·발 영역을 추출한다.
- ROI별 필수 PPE 항목을 다르게 설정할 수 있어야 한다.
- PPE 상태는 `Worn`, `Not Worn`, `Incorrect`, `Unknown`으로 관리한다.
- 가림, 화면 밖, 최소 판정 크기 미달은 `Not Worn`이 아니라 `Unknown`으로 처리한다.
- 동일 Track에서 설정된 시간 이상 미착용 상태가 지속될 때 Event를 발생시킨다.
- 1차 대상은 안전모, 안전화, 안전벨트·하네스로 한다. 안전조끼 등 추가 품목은 동일 Interface로 확장한다.
- 하네스 착용과 랜야드·후크 고정점 체결은 서로 다른 판정 기능으로 구분한다. 1차 기본 범위는 착용 여부이며 체결 여부는 현장 영상조건 검증 후 확정한다.

### AI-02. 작업자 쓰러짐

- Person Detection과 Tracking 결과를 공통 사용한다.
- Bounding Box 중심점 하강, 종횡비 변화 및 머리 높이 변화로 Fall Candidate를 선별한다.
- 후보에 대해서만 Lightweight Pose 또는 Temporal Model을 실행하여 CPU 부하를 제한한다.
- 상태는 `Standing`, `Walking`, `Bending`, `Crouching`, `Sitting`, `Falling`, `Lying`, `Unknown`으로 관리한다.
- `Falling → Lying → 지속시간`의 시간적 상태전이를 기반으로 쓰러짐을 확정한다.
- 앉기, 눕기 작업, 물건 줍기 및 부분가림을 주요 Hard Negative로 검증한다.

### AI-03. ROI-OBJECT

- 기본 Model은 설정 ROI 안에서 `Person`, `Forklift`, `Car`를 검출한다.
- 추가 객체 탐지 Model Package를 기능의 별도 역할로 연결할 수 있어야 하며 Camera/Stream Core와 Rule Engine 코드를 수정하지 않아야 한다.
- 각 Model Package는 Model ID, Version, CPU Runtime, 입력크기, 전처리, Label/Class Mapping 및 출력 Schema를 선언한다.
- 복수 Model의 중복 Class는 Model 우선순위, Class Alias 및 NMS/Fusion 정책으로 병합한다.
- 객체별 Track ID, Confidence, Bounding Box 및 ROI 상태를 출력한다.
- ROI별 허용·금지 Class, 진입, 이탈, 체류 및 Count Rule을 설정할 수 있어야 한다.
- Person과 Forklift/Car 간 거리·이동방향·예상경로를 사용하는 충돌위험 기능은 검출 결과를 사용하는 Rule 계층으로 구현한다.
- 충돌위험은 단순 객체 검출과 별도의 제품 기능으로 검증하며, 1차 포함 여부는 Pilot 성능으로 확정한다.

## 2.3 목표 제품 프로파일

아래 프로파일은 개발 목표이며, 최종 판매 사양은 Phase 0 및 Benchmark 결과로 확정한다.

| 구분 | 1차 목표 | 비고 |
|---|---|---|
| 제품 형태 | 범용 PC 또는 Industrial PC에 설치되는 Appliance형 S/W | 기준 H/W를 지정하여 출하 |
| 연산 방식 | x86-64 CPU 기반 | 내장 영상 디코더 활용 여부는 Phase 0 결정 |
| AI Runtime | CPU Execution Provider만 제품 기준으로 허용 | GPU/NPU는 별도 SKU 승인 전 제품 의존성으로 사용하지 않음 |
| 제품 SKU 후보 | 4채널 / 8채널 | 16채널은 Benchmark 후 2차 검토 |
| 입력 | RTSP, HTTP/HTTPS MJPEG, ONVIF Discovery/Profile | Generic Stream URL 수동입력 지원 |
| 필수 Codec | H.264 | H.265는 Runtime·특허·성능 검토 후 확정 |
| 영상 해상도 | AI Sub Stream 최대 1080p 목표 | 권장 AI 입력은 VGA~720p |
| AI 처리율 | 채널당 5 FPS 기준 | 모델별 최소 필요 FPS 별도 정의 |
| 관리 방식 | HTTPS Web UI | 현장 PC 직접 조작 없이 운영 |
| 저장 방식 | Event Snapshot 및 Pre/Post Event Clip | 연속 녹화 NVR 기능 제외 |
| 외부 연동 | REST API, MQTT, Relay/USB Alarm | Webhook은 선택 기능 |
| 배포망 | 폐쇄망 및 인터넷 연결망 | 오프라인 설치·업데이트 지원 |

## 2.4 기준 플랫폼 결정 항목

Phase 0 종료 전에 다음 항목을 결정하고 `PRODUCT_SPECIFICATION.md`에 고정한다.

- 기준 CPU, 코어 수 및 지원 CPU 명령어
- RAM 최소/권장 용량
- SSD 최소 용량, 내구도 및 저장 가능 이벤트 수
- 지원 OS 및 버전, 지원 종료일
- 설치 방식: Native Service 또는 Container
- 지원 Browser 및 최소 버전
- NIC 수, 고정 IP/DHCP, Dual LAN 운용 방식
- 지원 RTSP Transport: TCP/UDP
- 지원 Codec/Profile/Resolution/FPS 조합
- 기준 카메라 및 VMS 호환 목록
- Relay/USB Alarm 기준 장치
- 동작 온도, 전원복구, Watchdog 요구사항

---

# 3. 개발 범위

## 3.1 필수 개발 범위

### A. Camera 및 Stream Platform

- Camera 등록·수정·삭제·사용중지
- ONVIF Discovery, Profile 조회 및 RTSP URL 생성
- Generic RTSP URL 수동등록
- HTTP/HTTPS Multipart MJPEG URL 수동등록
- Main/Sub Stream 분리 설정
- RTSP TCP/UDP 선택 및 연결 Timeout 설정
- Stream 수신, Decode, Frame Queue 및 Drop Policy
- Display FPS와 AI FPS 분리
- 카메라 상태 감시 및 지수형 Backoff 기반 자동 재연결
- 손상 프레임, Timestamp 역행, Codec 변경 예외처리
- Camera별 연결·재연결·Last Frame 진단정보
- NTP 기반 Server 시간 동기화 및 Camera 시간차 표시

### B. AI Model Platform

- 표준 AI Model Plug-in Interface
- 기능별 1:N Model Binding과 역할 기반 구성
- 동일 Frame·Model ID 추론결과 공유 및 중복실행 방지
- 추가 Object Model의 Class Mapping, 우선순위 및 Fusion 정책
- Model Package 등록·활성화·비활성화·삭제
- Model ID, Version, CPU Runtime, 입력 크기, 전처리, Label 및 출력 Schema 관리
- Camera별 AI 기능 할당
- Confidence, AI FPS 및 모델별 Parameter 설정
- Polygon 기반 다중 ROI 및 제외영역
- Detection Persistence 및 Tracking 연동
- Model Health, Inference Time, Queue Length 수집
- 모델 교체 시 설정 호환성 검사
- 승인된 이전 Model로 Rollback
- AI-01/02/03이 사용하는 Person/Object Detection 결과 공유
- Camera/Frame/ROI별 Inference Scheduling 및 중복추론 방지
- 기능별 Pipeline 활성화와 Camera별 License 적용
- PPE, Fall, Object 공통 출력 Schema와 기능별 확장 Metadata

### C. Rule 및 Event Platform

- Detection과 Alarm Event의 분리
- Camera/ROI/Class/Confidence/Persistence 조합 Rule
- Alarm Hold Time, Re-Alarm Interval 및 일정 Schedule
- 동일 객체·동일 이벤트 병합 및 중복 억제
- 이벤트 상태: New, Acknowledged, Resolved, False Positive
- Event DB 및 검색·필터·정렬·내보내기
- Snapshot 생성
- Pre/Post Event Clip 생성
- Clip 생성 실패, 저장공간 부족 및 DB 장애 예외처리
- Operator 확인자, 확인시각, Memo 및 처리이력 저장

### D. Web Management

- 최초 접속 Setup Wizard
- Dashboard 및 Live View
- Camera 및 Stream 설정
- AI Model, ROI 및 Rule 설정
- Event History, Snapshot 및 Clip 재생
- Event 확인·종결·오탐 처리
- Device/Camera/AI 상태 모니터링
- 사용자 및 역할 관리
- Network, Date/Time, Storage 설정
- Log, Audit, Backup/Restore, Diagnostics
- Software/Model Update 화면
- 주요 설정 변경 전 검증 및 확인 절차

### E. External Interface

- Versioned REST API 및 OpenAPI 문서
- MQTT Event/Status Publish
- Webhook 재전송 및 실패이력
- Relay 또는 검증된 USB Alarm 장치 제어
- API 인증, Rate Limit, Timeout 및 오류코드 표준화
- Event Schema Version 관리
- 외부 연동 실패가 AI Core를 중단시키지 않는 격리 구조

### F. Security 및 Privacy

- 제품별 초기 임시 비밀번호 또는 최초 등록 절차
- 최초 로그인 시 관리자 비밀번호 설정
- HTTPS 기본 적용 및 인증서 교체
- Admin, Operator, Viewer 역할 기반 접근제어
- 로그인 실패 제한, 계정 잠금 및 Session Timeout
- Camera/API/MQTT Credential 암호화 저장
- 최소 권한 Service Account 및 불필요 Port 차단
- 사용자 로그인, 설정 변경, 영상 열람·반출 Audit Log
- Event 영상 보존기간 및 용량 기준 자동삭제
- 영상 반출 시 사용자·시각·대상 기록
- 선택적 Privacy Mask 및 Export Watermark
- Snapshot/Clip 무결성 Hash
- 의존성 목록, 오픈소스 라이선스 및 SBOM 생성
- 취약점 점검, 보안 패치 및 보안사고 대응 절차

### G. Reliability 및 Maintenance

- OS 부팅 후 Service 자동실행
- Camera, Decoder, AI Worker 및 Web Service 독립 상태감시
- Worker 장애 격리 및 단계적 자동복구
- 복구 반복 실패 시 알람과 Safe Degraded Mode
- Hardware/Software Watchdog 연동
- Log Rotation 및 저장용량 보호
- DB Backup, 무결성 검사 및 Restore 검증
- 설정 Export/Import 및 Version Migration
- 진단 패키지 생성: 버전, 설정, 로그, 상태정보
- 서명된 오프라인 Update Package
- Update 전 호환성·용량 검증
- 설치 실패 또는 부팅 실패 시 자동 Rollback
- Factory Reset 범위와 보존 데이터 선택

## 3.2 조건부 범위

다음 기능은 1차 Release Candidate 성능 여유와 고객 요구가 확인된 경우 포함한다.

- AI Overlay RTSP 출력
- H.265 전체 Profile 지원
- Digital I/O 추가 모듈
- 특정 VMS 전용 Adapter
- 다국어 UI

## 3.3 1차 개발 제외 범위

- Fire/Smoke 등 PPE·Fall·Object 이외의 추가 AI 기능 Pipeline
- 전체 영상을 장기간 저장하는 NVR 기능
- 얼굴인식 및 생체정보 분석
- 중앙 Fleet Management Server
- Cloud SaaS 관제 서비스
- 16채널 이상 제품 보증
- AI 학습·라벨링 Platform
- 원격 Model 일괄배포 및 대규모 OTA
- 고객별 Custom VMS Driver의 무제한 지원
- 모바일 전용 App

제외 기능은 별도 변경요청과 일정·비용 승인을 거쳐야 한다.

---

# 4. 권장 시스템 구조

```text
IP Camera / Existing CCTV
          │
      RTSP / ONVIF
          │
┌─────────▼──────────────────────────────────┐
│ AI Edge Vision Server                      │
│                                            │
│ Camera Manager ─ Stream Worker ─ Decoder   │
│                         │                  │
│                    Frame Broker            │
│                    ┌────┴────┐             │
│                    │         │             │
│              Live View   AI Worker         │
│                              │             │
│                    Tracking / ROI           │
│                              │             │
│                    Rule / Event Engine      │
│                    ┌─────────┴─────────┐    │
│                 Event DB        Media Store │
│                    │        Snapshot / Clip │
│                                            │
│ Web/API │ MQTT │ Alarm │ Health │ Update   │
└────┬────────┬────────┬────────┬─────────────┘
     │        │        │        │
   Browser   VMS    External  Maintenance
                   System
```

## 4.1 구조 원칙

1. Camera/Stream, AI, Rule/Event, Interface를 분리한다.
2. Camera별 Stream Worker와 AI Worker 장애를 격리한다.
3. 설정과 Event Schema에는 명시적 Version을 부여한다.
4. 느린 외부 API나 저장장치가 AI 추론을 Block하지 않도록 Queue를 분리한다.
5. Queue가 가득 찰 경우 오래된 AI Frame을 우선 폐기하되 Event 증거 프레임은 보호한다.
6. 모든 Module은 Health, Metric 및 오류 원인을 외부에 제공한다.
7. Model Package는 코드, 설정, 전처리, Label 및 호환 Runtime을 하나의 배포 단위로 관리한다.

---

# 5. 비기능 요구사항 및 잠정 합격 기준

아래 값은 개발 기준선이다. Phase 0 Benchmark 결과와 고객 요구를 반영하여 M1 Gate에서 최종 승인한다.

## 5.1 성능

| ID | 항목 | 잠정 합격 기준 |
|---|---|---|
| NFR-P01 | 기준 부하 | 기준 H/W에서 8채널 1080p H.264 입력, 채널당 AI 5 FPS 지속 처리 |
| NFR-P02 | CPU | 기준 부하에서 1시간 평균 75% 이하, p95 85% 이하 |
| NFR-P03 | Memory | 기준 부하에서 80% 이하, 7일 시험 중 지속 증가 추세 없음 |
| NFR-P04 | 이벤트 지연 | Frame 수신부터 Web/API Alarm까지 p95 2초 이하 |
| NFR-P05 | Frame Queue | 정상 네트워크에서 AI 처리대상 Frame Drop 1% 이하 |
| NFR-P06 | Web 응답 | 일반 설정·검색 API p95 1초 이하, Clip 조회 제외 |
| NFR-P07 | 저장 | 저장 정책 적용 중 Disk 사용률 상한을 초과하지 않음 |

## 5.2 안정성 및 복구

| ID | 항목 | 잠정 합격 기준 |
|---|---|---|
| NFR-R01 | Camera 복구 | Network 복구 후 p95 30초 이내 Stream 및 AI 재개 |
| NFR-R02 | AI Worker 복구 | 비정상 종료 후 60초 이내 자동복구 |
| NFR-R03 | 전원복구 | 전원 인가 후 별도 로그인 없이 Service 자동실행 |
| NFR-R04 | 장기운전 | 7일 연속시험 중 Severity 1 장애, Service 수동재시작 및 Event DB 손상 0건 |
| NFR-R05 | 가용성 | 30일 Pilot 중 계획정지 제외 99.5% 이상 |
| NFR-R06 | Disk Full | 신규 Clip 제한 또는 순환삭제 후 Core 분석과 Alarm은 계속 동작 |
| NFR-R07 | Update 실패 | 이전 정상 버전으로 자동 또는 1회 조작 내 Rollback 가능 |
| NFR-R08 | Backup | 설정·DB Backup 복구시험 성공, 복구 절차 문서화 |

## 5.3 보안

| ID | 항목 | 합격 기준 |
|---|---|---|
| NFR-S01 | 기본 계정 | 공통 고정 기본 비밀번호 없음 |
| NFR-S02 | 전송보호 | Web/API/MQTT Credential 전송 구간 암호화 |
| NFR-S03 | 권한 | 역할별 허용되지 않은 화면·API 접근 차단시험 통과 |
| NFR-S04 | 비밀정보 | Camera/API 비밀번호가 평문 파일·Log·Backup에 노출되지 않음 |
| NFR-S05 | 업데이트 | 서명되지 않거나 변조된 Package 설치 거부 |
| NFR-S06 | 공급망 | Release별 SBOM 및 오픈소스 고지서 생성 |
| NFR-S07 | 취약점 | 출시 시 알려진 Critical 취약점 0건, High는 승인된 예외만 허용 |
| NFR-S08 | 감사 | 로그인·설정·권한·반출·업데이트 이력의 사용자와 시각 추적 가능 |

---

# 6. AI 성능 검증 계획

## 6.1 모델별 승인 문서

각 AI 기능은 배포 전에 `MODEL_CARD_<MODEL_ID>.md`를 작성한다.

- 모델 목적 및 금지 용도
- 지원 객체·상황·카메라 조건
- 학습·검증 데이터 개요 및 사용권한
- 입력 해상도와 권장 설치조건
- Precision, Recall, F1 및 PR Curve
- 카메라·시간당 False Alarm 수
- 최소 검출 크기 및 거리
- 주간·야간·역광·비·안개·가림 조건별 결과
- 알려진 실패조건과 운영자 주의사항
- Runtime, 전처리, Label 및 Model Version
- 승인자와 승인일

## 6.2 검증 데이터 기준

- 학습 데이터와 중복되지 않는 독립 검증 세트 사용
- 실제 설치 카메라와 유사한 화각·압축·조명 조건 포함
- 주간/야간, 실내/실외, 계절, 악천후 및 부분가림 포함
- 설치 유형별 정상영상과 Hard Negative 충분히 포함
- Ground Truth 작성·검수 절차와 오류 수정이력 유지
- 고객 영상 사용 시 적법한 처리 근거와 보존·삭제 절차 확인

## 6.3 AI Release Gate

모델별 Precision/Recall/False Alarm 목표는 제품 담당자와 고객 시나리오 담당자가 M1 Gate에서 수치로 승인한다. 목표가 승인되지 않은 모델은 Pilot 및 제품 License 대상에 포함하지 않는다.

Pilot 중에는 다음 지표를 수집한다.

- Event 수, True Positive, False Positive, False Negative
- 카메라·일 단위 오탐 수
- 시간대·날씨·ROI별 성능
- Confidence 분포와 Threshold 변경이력
- 설치환경 변화에 따른 성능저하
- Operator가 False Positive로 분류한 비율

## 6.4 기능별 필수 검증 항목

| 기능 | 필수 검증 항목 | 주요 Hard Negative |
|---|---|---|
| ROI-PERSON-PPE | PPE 항목별 Precision/Recall, Unknown 비율, 작업자·일 기준 오탐, 최소 Person 크기 | 일반 모자, 장비 가림, 쪼그림, 화면 밖 신체부위 |
| 작업자 쓰러짐 | Event Recall, 오탐/카메라·일, 쓰러짐 확정 지연, 가림조건 결과 | 앉기, 눕기 작업, 물건 줍기, 기어가기, 작업자 중첩 |
| ROI-OBJECT | Model/Class별 Precision/Recall, 복수 Model 병합 정확도, Tracking 유지율, ROI 진입·이탈 정확도 | 중복 Class, 객체 중첩, 원거리 객체, 야간, 역광, 부분가림 |

기능별 합격 수치는 데이터와 설치조건을 확인한 후 M1에서 확정한다. 모든 결과는 Frame 단위 지표뿐 아니라 실제 운영에 직접 영향을 주는 Event 단위 지표로 함께 평가한다.

---

# 7. Event 영상 및 개인정보 처리 기준

## 7.1 저장 정책

- 원본 전체영상은 저장하지 않고 Event 전후 구간만 저장한다.
- 기본 Draft는 Pre-Event 5초, Post-Event 10초로 한다.
- 보존기간은 고객 정책과 관련 법령 검토 후 설정하며 자동삭제를 지원한다.
- 기간기준과 용량기준이 충돌하면 먼저 도달한 기준을 적용한다.
- Disk 임계치 도달 시 삭제, Clip 중지, Alarm 유지 순서를 정책으로 정의한다.
- 삭제·반출·보존기간 변경을 Audit Log에 기록한다.

## 7.2 접근 및 반출

- Viewer는 Live View와 허용된 Event만 조회한다.
- Operator는 Event 상태를 변경할 수 있으나 사용자·보안 설정은 변경할 수 없다.
- Admin은 설정과 사용자 권한을 관리한다.
- 영상 Download는 권한을 분리하고 사용자, 사유, 대상, 시각을 기록한다.
- 필요 시 Privacy Mask, Watermark, Export 암호화를 적용한다.
- Snapshot/Clip에 Event ID, Camera ID, Server Time, Model Version을 연결한다.

## 7.3 책임 구분

제품 공급자는 보존·접근·삭제 기능과 안전한 기본값을 제공한다. 카메라 설치 목적, 안내, 실제 보존기간 및 정보주체 대응 등 운영자 책임 항목은 계약서와 관리자 매뉴얼에 명확히 구분한다.

---

# 8. 개발 단계 및 일정

전체 기간은 기존 코드가 재사용 가능하고 아래 권장 인력이 병렬 투입된다는 전제로 24주로 계획한다. Phase 0 결과에 따라 일정과 범위를 재승인한다.

| 단계 | 기간 | 주요 내용 | 주요 산출물 | 종료 Gate |
|---|---:|---|---|---|
| Phase 0. 현행 분석·요구 확정 | 1~2주 | 코드, 모델, 성능, 라이선스, H/W 분석 | Current Architecture, Gap, PRD, 기준 H/W 후보 | M1 범위·사양 승인 |
| Phase 1. Platform Foundation | 3~6주 | 설정, Service 구조, RTSP/MJPEG/ONVIF, Worker, Logging | Stream Core, Camera 호환시험 | M2 4채널 안정 Stream |
| Phase 2. AI·ROI·Rule | 5~9주 | CPU Multi-model SDK, 공통 Person/Object, PPE, Fall, Object Pipeline, ROI, Tracking, Rule | AI SDK, 3개 기본 기능 Pipeline, Model Card 초안 | M3 기능별 End-to-End 시험 |
| Phase 3. Event·Storage·Web | 7~12주 | DB, Snapshot/Clip, 검색, Dashboard, RBAC | Web MVP, Event DB, Storage 정책 | M4 End-to-End Event |
| Phase 4. Interface·Security | 10~15주 | REST, MQTT, Alarm, HTTPS, Audit, SBOM | API Spec, Security Test, Integration | M5 외부연동·보안 승인 |
| Phase 5. Reliability·Update | 13~17주 | Watchdog, Backup/Restore, Update/Rollback, Diagnostics | 설치·업데이트 Package | M6 장애복구시험 통과 |
| Phase 6. System Verification | 16~20주 | 8채널 Benchmark, 72시간/7일 시험, AI 검증 | Benchmark, Validation, RC1 | M7 Pilot 승인 |
| Phase 7. Field Pilot·Release | 21~24주 | 30일 Pilot, 결함수정, 문서·교육·출시심사 | RC2, Manuals, Release Note | M8 Go/No-Go |

## 8.1 일정 운영 원칙

- Security, Logging 및 Test는 마지막 단계가 아니라 각 Phase의 완료 조건으로 적용한다.
- Phase 간 중첩은 허용하되 선행 Interface와 데이터 구조는 문서 승인 후 개발한다.
- Critical 결함 수정으로 Acceptance Criteria가 변경되면 Change Control을 수행한다.
- 2주 단위 Sprint, 주간 Risk Review, Phase 종료 Demo를 기본으로 한다.
- 신규 AI 기능 추가는 Platform Release 일정과 분리하여 관리한다.

---

# 9. 상세 WBS

| ID | 작업 | 우선도 | 담당 역할 | 완료 기준 |
|---|---|---|---|---|
| W01 | 기존 코드 및 의존성 분석 | P0 | Architect | Current Architecture 승인 |
| W02 | 기준 H/W/OS 결정 | P0 | Architect/QA | 재현 가능한 기준환경 확보 |
| W03 | Camera/Stream Worker 분리 | P0 | Video Engineer | Camera 장애 격리시험 통과 |
| W04 | RTSP/MJPEG 수신·재연결 | P0 | Video Engineer | NFR-R01 통과 |
| W05 | ONVIF Discovery/Profile | P0 | Video Engineer | 3개 이상 제조사 등록시험 |
| W06 | Frame Broker·Sampling | P0 | Video/AI Engineer | FPS·Drop Metric 제공 |
| W07 | AI Plug-in SDK | P0 | AI Engineer | Core 수정 없이 모델 교체 |
| W08 | Model Package/Version | P0 | AI Engineer | 설치·검증·Rollback 성공 |
| W09 | ROI/Tracking/Persistence | P0 | AI Engineer | Unit/Scenario Test 통과 |
| W09-1 | ROI-PERSON-PPE Pipeline | P0 | AI Engineer | PPE 상태·Unknown·지속 Rule 시험 통과 |
| W09-2 | 작업자 쓰러짐 Pipeline | P0 | AI Engineer | 상태전이·확정지연 시험 통과 |
| W09-3 | ROI-OBJECT Pipeline | P0 | AI Engineer | 기본 및 추가 Object Model/Class와 ROI Rule 시험 통과 |
| W09-4 | 기능별 1:N Model Binding | P0 | Architect/AI | PPE/Fall/Object별 복수 Model 연결·교체 시험 통과 |
| W09-5 | 공통 추론결과 공유 | P0 | Architect/AI | AI-01/02/03의 동일 Model 중복실행 제거 확인 |
| W10 | Rule/Event Engine | P0 | Backend Engineer | 중복·재알람 시험 통과 |
| W11 | Event DB/Search | P0 | Backend Engineer | 검색·상태변경·Migration 시험 |
| W12 | Snapshot/Event Clip | P0 | Video/Backend | Pre/Post·병합·실패시험 통과 |
| W13 | Web Dashboard/Live View | P0 | Web Engineer | 지원 Browser 시험 통과 |
| W14 | RBAC/Audit | P0 | Backend/Security | NFR-S03/S08 통과 |
| W15 | REST API/OpenAPI | P0 | Backend Engineer | Contract Test 통과 |
| W16 | MQTT/Webhook | P1 | Backend Engineer | 재연결·재전송 시험 통과 |
| W17 | Relay/USB Alarm | P0 | Integration Engineer | 장치 연결·실패시험 통과 |
| W18 | Health/Metric/Diagnostics | P0 | Platform Engineer | 진단 Package 생성 가능 |
| W19 | Watchdog/Auto Recovery | P0 | Platform Engineer | Fault Injection 시험 통과 |
| W20 | Backup/Restore | P0 | Backend/QA | 실제 복원 시험 통과 |
| W21 | Signed Update/Rollback | P0 | Platform/Security | 실패 복구시험 통과 |
| W22 | SBOM/OSS/Vulnerability | P0 | Security/Release | 출시 Checklist 통과 |
| W23 | Benchmark/Endurance | P0 | QA | NFR 결과 보고서 승인 |
| W24 | AI Validation/Pilot | P0 | AI/QA/Product | 모델별 목표 달성 |
| W25 | 설치·운영·API 문서 | P0 | Tech Writer/Owner | 현장 설치 Dry Run 통과 |

---

# 10. 권장 개발 조직

| 역할 | 권장 투입 | 주요 책임 |
|---|---:|---|
| Product Owner/PM | 0.5~1명 | 범위, 고객 시나리오, 우선순위, Gate 승인 |
| Software Architect/Tech Lead | 1명 | 구조, Interface, 코드 품질, 기술 의사결정 |
| Video/Platform Engineer | 1명 | RTSP, ONVIF, Decode, Recording, Watchdog |
| AI Engineer | 1명 | Model SDK, 최적화, 검증, Model Package |
| Backend Engineer | 1명 | Event, DB, REST, MQTT, Security |
| Frontend Engineer | 1명 | Web UI, Live View, 운영 UX |
| QA/Validation Engineer | 1명 | 자동화, 호환성, 성능, 장기 및 Pilot 시험 |
| DevOps/Security | 0.5명 | Build, Package, SBOM, 취약점, Update 서명 |
| Field/Integration Engineer | 0.5명 | 카메라·VMS·Alarm·현장 Pilot |

동일 인력이 여러 역할을 겸임할 수 있으나, 평균 4명 미만이면 병렬 일정이 성립하지 않으므로 범위를 축소하거나 일정을 재산정한다.

---

# 11. 시험 계획

## 11.1 시험 구분

- Unit Test: Rule, 상태전이, 설정검증, 데이터 변환
- Contract Test: AI Plug-in, REST API, MQTT Schema
- Integration Test: Camera→AI→Rule→Event→Alarm 전 구간
- Compatibility Test: 제조사, 모델, Firmware, Codec 조합
- Performance Test: 채널 수, AI FPS, 지연, CPU/RAM/온도
- Fault Injection: Network, Camera, Process, DB, Disk, 전원 장애
- Security Test: 인증, 권한, Session, Secret, Package 변조
- Upgrade Test: 이전 설정/DB Migration, 실패 Rollback
- Endurance Test: 24시간, 72시간, 7일
- Field Pilot: 30일 목표, 실제 운영자 확인

## 11.2 카메라 호환성 매트릭스

최소 3개 제조사만을 기준으로 하지 않고 다음 조합을 기록한다.

| 제조사 | 모델 | Firmware | Codec/Profile | 해상도/FPS | ONVIF | RTSP TCP | RTSP UDP | Main/Sub | 결과 |
|---|---|---|---|---|---|---|---|---|---|
| 입력 | 입력 | 입력 | 입력 | 입력 | Pass/Fail | Pass/Fail | Pass/Fail | Pass/Fail | 비고 |

## 11.3 결함 등급

| 등급 | 정의 | Release 처리 |
|---|---|---|
| Severity 1 | 분석·알람 전체중단, 데이터 손상, 중대한 보안 문제 | 미해결 상태 출시 금지 |
| Severity 2 | 주요 기능 실패, 자동복구 불가, 중요한 오탐·미탐 문제 | 원칙적으로 출시 금지 |
| Severity 3 | 우회 가능한 기능·UI 문제 | 승인된 계획이 있을 경우 허용 |
| Severity 4 | 경미한 표시·문서 문제 | Release Note에 기록 가능 |

---

# 12. Release 및 운영 정책

## 12.1 Version 정책

- 제품 S/W, DB Schema, API, Event Schema, AI Model을 개별 Version으로 관리한다.
- Release Package에는 호환 가능한 Model·DB·OS 범위를 명시한다.
- API의 Breaking Change는 Major Version에서만 허용한다.
- 설정 및 DB Migration은 자동화하고 Rollback 가능 여부를 사전 표시한다.

## 12.2 Update 정책

- 1차 제품은 서명된 USB/Local File 기반 오프라인 Update를 필수로 한다.
- 인터넷 연결 시에도 Update를 자동 설치하지 않고 관리자의 승인 절차를 둔다.
- 설치 전 Backup, 저장공간, Package 서명 및 호환성을 검사한다.
- 실패 시 이전 정상 Version으로 복구하고 Audit Log를 남긴다.
- 중앙 원격 배포는 2차 범위로 분리한다.

## 12.3 지원 정책

출시 전 다음 정책을 사업부와 합의한다.

- 제품 보증기간
- 기능 Release 및 보안 Patch 주기
- OS·AI Model 지원 종료 기준
- Severity별 응답·복구 목표시간
- 현장지원과 원격지원 범위
- 원격접속 승인 및 작업이력 보존
- 고객 제공 데이터의 수집·보관·삭제 절차

---

# 13. 단계별 산출물

## 13.1 개발 문서

- `PRODUCT_REQUIREMENTS.md`
- `PRODUCT_SPECIFICATION.md`
- `CURRENT_ARCHITECTURE.md`
- `TARGET_ARCHITECTURE.md`
- `GAP_ANALYSIS.md`
- `INTERFACE_SPECIFICATION.md`
- `API_SPEC.md`
- `EVENT_SCHEMA.md`
- `SECURITY_THREAT_MODEL.md`
- `PRIVACY_AND_RETENTION_POLICY.md`
- `UPDATE_AND_ROLLBACK_SPEC.md`

## 13.2 시험·출시 문서

- `TEST_PLAN.md`
- `CAMERA_COMPATIBILITY_MATRIX.md`
- `AI_VALIDATION_REPORT.md`
- `PERFORMANCE_BENCHMARK_REPORT.md`
- `ENDURANCE_TEST_REPORT.md`
- `SECURITY_TEST_REPORT.md`
- `SBOM`
- `OPEN_SOURCE_NOTICES`
- `PILOT_REPORT.md`
- `RELEASE_CHECKLIST.md`
- `RELEASE_NOTES.md`

## 13.3 사용자 문서

- Quick Installation Guide
- Administrator Manual
- Operator Manual
- API/Integration Manual
- Backup/Restore Guide
- Update/Rollback Guide
- Troubleshooting Guide

---

# 14. 주요 위험과 대응

| 위험 | 영향 | 대응 |
|---|---|---|
| 기존 코드 결합도가 높음 | 일정 증가, 회귀결함 | Phase 0 분석, Characterization Test 후 단계적 분리 |
| CPU 성능 부족 | 목표 채널 수 미달 | Sub Stream, Sampling, 경량모델, SKU 분리 |
| 제조사별 RTSP 차이 | 연결 불안정 | 호환성 매트릭스, Adapter 계층, Generic URL 제공 |
| AI 오탐·미탐 | 현장 신뢰 저하 | 조건별 데이터셋, Rule/Persistence, Model Gate |
| Event Clip I/O 부하 | 추론 지연·Disk 장애 | 비동기 Recording, 저장 Queue, SSD 기준 사양 |
| H.265 비용·호환 문제 | 원가·출시 지연 | Phase 0 라이선스 검토, H.264 기준선 유지 |
| 보안 기능 후순위화 | 출시 지연·취약점 | 각 Phase DoD에 Security Test 포함 |
| 업데이트 실패 | 현장 방문 증가 | 서명, 사전검증, Backup 및 Rollback |
| 개인정보 처리 미정 | 납품·운영 리스크 | 보존·반출 정책과 책임분담을 계약 전 확정 |
| 인력 부족 | 24주 일정 불가 | M1에서 인력·범위·일정 동시 승인 |
| 요구사항 증가 | 일정·원가 초과 | Change Request와 Impact Analysis 의무화 |

---

# 15. Go/No-Go 출시 기준

다음 조건을 모두 충족해야 정식 출시한다.

1. 승인된 기준 H/W에서 성능 NFR을 충족한다.
2. 7일 Endurance Test와 30일 Pilot을 통과한다.
3. 지원 대상 Camera/VMS 호환성 목록이 확정되어 있다.
4. 출시 AI 모델이 승인된 정확도와 오탐 기준을 충족한다.
5. Severity 1·2 미해결 결함이 없다.
6. 전원·Network·Camera·Process·Disk 장애 복구시험을 통과한다.
7. Backup/Restore와 Update/Rollback 실증이 완료되었다.
8. Critical 보안 취약점이 없고 SBOM과 OSS 고지서가 준비되었다.
9. 영상 보존·삭제·접근·반출 정책이 제품과 문서에 반영되었다.
10. 설치·관리·API·장애대응 문서가 현장 Dry Run을 통과했다.
11. 제품 가격, License, 보증 및 유지보수 정책이 승인되었다.
12. 판매 형태에 따른 인증·계약·개인정보 검토가 완료되었다.

---

# 16. 개발 착수 후 최초 2주 실행 항목

## Week 1

- Repository와 실행환경 확보
- 기존 프로그램 Build/Run 재현
- Camera 입력부터 AI 결과까지 Current Flow 추적
- 외부 Library, Model, Codec 및 License 목록 작성
- 1/4 Camera 기준 CPU, Memory, FPS, Latency Baseline 측정
- 기존 기능 Characterization Test 작성
- 알려진 장애와 현장 요구 수집

## Week 2

- Current Architecture와 Gap Analysis 완료
- 기준 H/W/OS 후보 비교
- 4/8채널 Benchmark 계획 확정
- Product Requirement와 NFR 수치 승인
- 3개 기본 AI 기능별 Model 역할, 대상 Class, 설치조건 및 성능 목표 승인
- MVP, 제외범위, 인력, 일정 및 Pilot 현장 확정
- M1 Go/No-Go 회의

## M1에서 반드시 결정할 사항

- PPE 세부항목과 하네스 체결 여부 포함 범위
- 쓰러짐 확정시간과 긴급알람 정책
- ROI-OBJECT의 기본 Class, 추가 Model 연결정책 및 충돌위험 기능 포함 여부
- 4채널/8채널 SKU 여부
- 기준 H/W와 OS
- 필수 Codec과 Camera 목록
- AI 정확도 및 오탐 목표
- Event 보존기간 기본값
- 외부 Interface 우선순위
- Pilot 장소와 운영기간
- 인력과 예산
- 출시 목표일

---

# 17. 최종 개발 원칙

> AI Edge Vision Server는 AI Demo가 아니라 CCTV 현장에 설치되어 지속 운영되는 제품이다. 모든 기능은 정확도뿐 아니라 호환성, 장애격리, 자동복구, 보안, 개인정보 보호, 업데이트 및 유지보수 가능성을 함께 만족해야 한다.

의사결정 우선순위는 다음과 같다.

1. 현장 안전과 데이터 보호
2. 장시간 운영 안정성
3. Camera 및 VMS 호환성
4. AI 검출 성능
5. 유지보수성과 확장성
6. 부가 기능과 화면 효과
