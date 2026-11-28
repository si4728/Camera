# Target Architecture

```text
IP Camera / ONVIF
        |
Camera + Stream adapters
        |
Frame Broker ---- Live View
        |
Multi-model Scheduler -> Shared Model Cache -> Tracking -> Feature Pipelines
        |                 |                         |       PPE/Fall/Object
        |                 `-> Base + Site Object Models
        `-------------------------------> Rule Engine
                                               |
                                      Event Manager + DB
                                         |           |
                                    Media Store   Outbox
                                         |       REST/MQTT/Alarm
                               Web/API + RBAC + Audit

Cross-cutting: config versioning, health/metrics, secrets, watchdog,
backup/restore, signed update/rollback, diagnostics
```

## 경계 원칙

- Domain은 RTSP, DB, Web Framework와 독립적이다.
- Adapter 실패는 Core 처리와 다른 카메라 Worker를 중단시키지 않는다.
- 설정·API·Event·DB·Model은 각각 명시적 Version을 가진다.
- 제품 AI Runtime은 Edge CPU를 기준으로 하며 GPU/NPU는 승인된 별도 SKU에서만 사용한다.
- 기능은 역할 기반으로 하나 이상의 Model을 연결하며 동일 Frame·Model ID는 한 번만 추론한다.
- 추가 Object Model은 Package의 Label/Class Mapping과 출력 Schema 검증 후 Core 수정 없이 연결한다.
- AI Frame은 최신성을 우선하되 Event 증거 프레임은 별도 보호 저장소를 사용한다.
- 외부 발행은 transactional outbox와 재시도로 격리한다.
