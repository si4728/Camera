"""애플리케이션 설정.

pydantic-settings 기반으로 backend/.env를 읽어 타입이 검증된 설정값을 제공한다.
"""

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/.env를 실행 위치(cwd)와 무관하게 항상 찾을 수 있도록 절대 경로로 지정한다.
# (config.py -> core -> app -> backend)
_BACKEND_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """환경변수(backend/.env)로부터 로드되는 앱 설정."""

    model_config = SettingsConfigDict(
        env_file=_BACKEND_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- 앱 공통 ---
    app_env: str = "local"
    log_level: str = "INFO"
    host: str = "0.0.0.0"
    port: int = 8000

    # --- DB ---
    database_url: str = "postgresql+psycopg://onvision:onvision@localhost:5432/onvision"

    # --- NVR 연동(엠스톤 Live API) ---
    nvr_connect_timeout_sec: float = 5.0
    nvr_stream_read_timeout_sec: float = 30.0

    # --- 마크로버 API 연동(표준 이벤트 8종 + HIGH_TEMP 온도, 공통 BASE_URL) ---
    # 두 API는 같은 host를 공유하고 경로만 다르다: POST {base_url}/mkv1/rcv/event
    # (표준 8종), POST {base_url}/mkv1/rcv/thermal(HIGH_TEMP).
    markrover_api_base_url: str = ""
    markrover_api_timeout_sec: float = 5.0
    markrover_api_username: str = ""
    markrover_api_password: str = ""

    # 마크로버 서버가 인증서 체인에서 중간 인증서를 함께 보내지 않아 Linux/OpenSSL
    # 환경에서 검증이 실패한다. 마크로버 쪽에서 fullchain을 서빙하도록 수정되면
    # 다시 true로 되돌린다.
    markrover_api_verify_ssl: bool = True

    # --- 자격증명 암호화(nvr_info.account_password 등 DB에 저장하는 외부 계정 비밀번호) ---
    # Fernet(대칭키) 암호화 키. 아래 명령으로 생성해 backend/.env에 실제 값을 넣는다:
    #   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    # 값이 비어 있으면 앱 기동 시점이 아니라 실제 암호화/복호화가 필요한 시점에
    # 에러를 낸다(app.core.security 참고).
    credential_encryption_key: str = ""

    # --- 비전 AI: 일반 카메라(가상펜스/충돌위험) 판정 모델 ---
    # GeneralCameraDetector(person/forklift 등) onnx 모델 파일 경로.
    general_camera_model_path: str = ""
    # onnx 모델의 클래스 출력 순서를 쉼표로 나열(예: "forklift,person,truck").
    general_camera_class_names: str = ""
    # 가상펜스/충돌위험 추론 간격(초). YOLO 모델이 여러 개(PPE 등) 같은 GPU를
    # 나눠 쓰므로, 매 프레임 그대로 추론하지 않고 이 간격만큼만 실행한다.
    general_camera_inference_interval_sec: float = 0.5
    # 탐지 신뢰도(confidence) 임계값. NMS에서 이 값 미만의 박스는 버린다 - 낮추면
    # 미탐(놓침)이 줄고 오탐이 늘며, 높이면 그 반대다. 모델별로 특성이 달라
    # PPE/전도와 별도 값으로 둔다(vision_ai/.../utils/ops.py의 conf_thres로 전달됨).
    general_camera_conf_threshold: float = Field(default=0.3, ge=0.0, le=1.0)
    # 충돌위험 접근 판정 임계값. 예측 중심 거리가 현재 중심 거리의 이 비율 미만으로
    # 줄어들어야 "서로 접근 중"으로 보고 충돌위험을 발생시킨다 - 지게차에 탑승한
    # 운전자는 지게차와 항상 겹쳐 있지만 함께 이동해 상대 거리가 유지되므로 이
    # 조건으로 걸러진다(vision_ai/.../collision.py 참고). 낮출수록 확실히 접근할
    # 때만 잡아 오탐이 줄고 놓침이 늘며, 높일수록 민감해진다. 0은 어떤 경우에도
    # 접근으로 보지 않아 충돌위험이 영영 발생하지 않으므로 허용하지 않는다.
    collision_approach_ratio: float = Field(default=0.9, gt=0.0, le=1.0)

    # --- 비전 AI: PPE(보호구 미착용) 판정 모델 ---
    # PPEDetector(helmet/belt/hook/shoes 8클래스) onnx 모델 파일 경로.
    ppe_model_path: str = ""
    # onnx 모델의 8개 클래스 출력 순서를 쉼표로 나열
    # (예: "helmet_wear,helmet_no_wear,belt_wear,belt_no_wear,
    #       hook_connected,hook_not_connected,shoes_wear,shoes_no_wear").
    ppe_class_names: str = ""
    # 위 클래스 중 "미착용/미연결"에 해당하는 위반 클래스만 쉼표로 나열
    # (예: "helmet_no_wear,belt_no_wear,hook_not_connected,shoes_no_wear").
    ppe_unsafe_classes: str = ""
    # PPE 추론 간격(초). 보호구 착용 상태는 급격히 안 바뀌는 특성상 가상펜스/
    # 충돌위험(0.5초)보다 느슨하게 잡아도 됨 - 안전에 더 직결되는 것부터
    # 자주 보고, PPE는 상대적으로 덜 촘촘히 봄.
    ppe_inference_interval_sec: float = 1.0
    # PPE 탐지 신뢰도 임계값. 보호구는 작고 가려짐이 많아 일반 카메라(person/forklift)
    # 보다 낮게 잡아야 할 수 있어 별도 값으로 둔다.
    ppe_conf_threshold: float = Field(default=0.25, ge=0.0, le=1.0)

    # --- 비전 AI: 작업자 전도(FALL_DOWN) 판정 포즈 추정 모델 ---
    # PoseDetector(YOLO26-pose 등) onnx 모델 파일 경로. 비어 있으면(가상펜스/충돌위험,
    # PPE와 별개의 onnx 세션이 필요하기 때문) 전도 판정을 시작하지 않는다.
    fall_model_path: str = ""
    # 전도 추론 간격(초). 전도는 순간적으로 발생해 놓치면 안 되므로 가상펜스/
    # 충돌위험과 동일하게 0.5초로 촘촘히 본다(PPE처럼 느슨하게 볼 수 없음).
    # FallDetector의 "최근 N초" 판정 창도 이 값으로 역산하므로
    # (vision_ai/pipelines/general_camera/fall.py 참고), 실제 호출 주기와 반드시
    # 일치해야 한다.
    fall_inference_interval_sec: float = 0.5
    # 전도는 신뢰도 임계값이 두 단계로 나뉜다 - 탐지(PoseDetector)와 판정
    # (FallDetector)이 서로 다른 층이라 한 값으로 묶으면 한쪽만 조절할 수 없다.
    #
    # 1) 사람 탐지 신뢰도(PoseDetector.conf_thres). YOLO26-pose는 NMS-free라 출력이
    #    항상 고정 개수(예: 300행)로 나오는데, 이 값으로 저신뢰도 패딩 행을 걸러낸다
    #    (vision_ai/.../detector.py의 run_onnx_pose_inference 참고). 다른 모델(0.25)
    #    보다 높게 두는데, 애매한 자세를 전도로 잘못 잡는 것보다 확실한 사람만 골라
    #    판정에 넘기는 쪽이 낫기 때문이다.
    pose_conf_threshold: float = Field(default=0.5, ge=0.0, le=1.0)
    # 2) 키포인트 신뢰도(FallDetector.kp_conf_min). 위에서 통과한 사람 한 명 안에서,
    #    어깨/엉덩이 키포인트를 상체 기울기 계산에 쓸지 말지를 정한다. 이 값 미만인
    #    키포인트는 버려지고, 어깨·엉덩이 4점이 다 모이지 않으면 그 프레임은
    #    torso_angle 없이 bbox 비율만으로 판정된다(fall.py의 extract_fall_features
    #    참고) - 높이면 판정 근거가 줄고, 낮추면 부정확한 키포인트로 각도를 계산한다.
    fall_conf_threshold: float = Field(default=0.3, ge=0.0, le=1.0)

    # --- 비전 AI: 일반 카메라 문 개폐 감지(캘리브레이션은 현장 설치 데이터라 DB가 아닌
    # 로컬 파일로 관리, .env와 동일 성격) ---
    # calibration/calibrate_door.py가 만든 door_ch{channel_no}.json들이 있는 폴더 경로.
    # 비어 있으면 문 개폐 감지 기능을 쓰지 않는다.
    door_calibration_dir: str = ""

    # --- 비전 AI: 열화상 카메라 컬러바 OCR(PP-OCRv5) ---
    # 컬러바 상/하단 온도 라벨 판독 결과를 채택할 최소 신뢰도(rec_score). 이 값 미만은
    # 오판독으로 보고 버리며, 그 프레임 전체를 건너뛴다(값을 못 읽으면 색상->온도 변환
    # 자체가 불가능). 실측 기준 정상 판독은 0.86 이상, 오판독 사례가 0.72였다
    # (vision_ai/.../ocr_reader.py 주석 참고). 너무 높이면 프레임을 자주 버리게 된다.
    thermal_ocr_min_score: float = Field(default=0.8, ge=0.0, le=1.0)


@lru_cache
def get_settings() -> Settings:
    """Settings는 프로세스 생애주기 동안 한 번만 로드해 재사용한다."""
    return Settings()
