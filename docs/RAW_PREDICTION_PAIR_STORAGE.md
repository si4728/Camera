# raw·결과·예측 기록 동시 저장 — 2026-10-05

기존 annotated JPEG 및 기록을 보존했다. 선택된 저장 프레임마다 lossless raw PNG와 annotated JPEG, bounded prediction JSON을 같은 frame-id로 연결한다. 여러 객체/종류의 기록은 한 프레임의 동일 파일들을 공유한다. raw는 RGB24 입력의 픽셀 또는 원본 MJPEG의 decode 픽셀을 resize/overlay 없이 PNG로 저장한다. annotated는 그 배열의 copy에만 그린다. 이미 카메라가 영상에 박아 둔 자체 표시까지 제거한다는 의미는 아니다.

## 옵션

| 키 | 새 기본값 | 현재 개발 config |
|---|---|---|
| save_images | 기존 False 유지 | True |
| annotated | 기존 True 유지 | True |
| save_raw_images | False | True |
| save_predictions | False | True |
| record_links | 기존 False 유지 | True |
| diagnostic_frames | False | False |
| diagnostic_max_frames_per_camera | 20 | 20 |

save_images는 이미지 저장 master다. False면 raw/annotated 둘 다 없다. True + annotated=False + save_raw_images=True는 raw PNG만 저장하고 기존 image_path도 그 raw를 참조한다. save_raw_images=False면 기존 JPEG 동작을 유지한다. save_predictions는 독립 옵션이며 이미지 OFF에서도 JSON을 저장할 수 있다. record_links=False에서는 기존 개별 detection_records를 저장하지 않지만 save_predictions=True가 명시된 frame 재현 기록/sidecar는 저장한다. 모든 저장 옵션 OFF는 파일/DB 생성 없이 비활성이다.

빈 결과나 놓친 사람을 검토할 때 diagnostic_frames=True는 기존 cooldown/최소 간격/상태변화 제한으로 프레임을 선택하며 카메라별 최대 20개를 SQLite에 영구 집계한다. 재시작도 quota를 리셋하지 않는다. EmptyPredictions는 예측이 없다는 뜻이며 GT 빈 라벨/negative 학습 허가가 아니다. 예측이 있는 장면도 DiagnosticSample로 남길 수 있다. diagnostic 기록은 Event와 연결하지 않는다. 실제 개발 config에서는 상시 진단 저장을 활성화하지 않았다.

## 연결·재현 정보

frame-id는 camera/time/sequence/input payload hash로 만들고 기존 각 detection record의 metadata에 frame_assets를 넣는다. 두 이미지와 sidecar 경로·SHA256, raw decoded 픽셀 SHA256(BGR), 시각·camera/codec·해상도·inference 입력 hash를 보존한다. 원본 URI/auth는 포함하지 않는다. 기존 detection_records 테이블을 깨지 않고 detection_frames 테이블을 추가했다.

Object trace는 모델 버전/가중치 hash, input size/color order, letterbox ratio/padding, confidence/NMS, normalized source xyxy/class/score, confidence 탈락·NMS/invalid box·ROI 탈락/유지·최종 객체를 담는다. pre-NMS는 score≥min(confidence,0.05)의 상위 최대 200개만 저장하고 미기록 행 수를 명시한다. tiled 모드도 tile 창/변환 및 global NMS 조치를 기록하며 tile trace는 최대 16개다. raw tensor 상시 저장은 하지 않는다. PPE/Pose는 post-decode 관측·association 설정·최종 상태·Unknown 이유·모델 버전을 담고 model threshold 아래 raw row는 미기록 단계라고 명시한다. sidecar 자신의 hash는 순환 참조를 피하려 최종 durable DB frame record에 보존한다.

저장 실패는 각 raw/annotated/prediction status로 분리한다. raw 실패해도 가능한 annotated/JSON/판단을 보존하며 실패가 정상 영상 판단을 파괴하지 않는다. DB 실패 시 파일이 orphan일 가능성은 기존처럼 남기고 자동 삭제하지 않는다. 기존 cooldown/minimum interval/상태변화와 유형별 토글, 녹화 옵션, 카메라 및 인증은 유지했다. 운영 서버를 재시작하지 않았다.

## 검증·실제 새 자료

fixture 검증: RGB 원본 픽셀 무변조, MJPEG decoded 픽셀 일치, raw/overlay 분리, 동일 frame-id·여러 객체 공유, 각 옵션 OFF 조합, raw 쓰기 실패 격리, 재시작 linkage/hash/cooldown/quota, 빈 예측 GT 미확정. 최종 안전 회귀 164개 통과, 실패/오류 0, 네트워크 시험 7개 제외. `analysis/raw_prediction_pairs_stage_20261005_final` 참조.

승인된 camera1 /live/video1.mjpg 대상에서 정식 실행 권한으로 5초 bounded 새 시점 검증을 수행했다. 13프레임 처리, 5.26초(마지막 inference 포함), raw 2 PNG + annotated 2 JPEG + prediction 2 JSON, 검출 기록 14개다. 2560×1440, 동시 frame-id 연결과 raw 파일/픽셀 hash 모두 일치했다. confidence 0.25/NMS 0.45/input320/model weight hash 확인. 2프레임 자료의 pre-NMS 기록은 각각 58/60행이다. 전체 파일 약 12.8MB이며 PNG의 용량 비용이 있으므로 장기 저장량을 작다고 주장하지 않는다. 기존 cooldown에 따라 13프레임 전체를 저장하지 않았다.

자료 폴더: `analysis/camera1_raw_pairs_live_20261005/images/camera1-4001150c/2026-10-05`.
첫 frame-id: `2bed8828be78331a516e56a279dc2b92`.
둘째 frame-id: `ed404369733a96136a7c6f6a1b0fe4ad`.
각각 `_raw.png`, `_annotated.jpg`, `_predictions.json`이 있다. summary.json/pair_validation.json/records.db도 보존했다. raw와 annotated를 실제로 열어 overlay 분리를 확인했다. 이는 사용자 제공 overlay 폴더와 같은 시각의 자료가 아니라 새 수집이다. full-frame 사람 GT는 아직 미완성이므로 raw 전체를 빈 negative로 학습하지 않는다. 세션과 모델/runtime은 닫았고 capture 중 개발 config hash는 불변이었다. 다른 카메라 접속/운영 listener/경보/장치 제어는 실행하지 않았다.
