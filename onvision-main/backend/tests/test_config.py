"""`Settings`(pydantic-settings) 기본값과 환경변수 override 동작 확인"""

import pytest
from pydantic import ValidationError

from app.core.config import Settings


def test_settings_defaults() -> None:
    settings = Settings(_env_file=None)

    assert settings.app_env == "local"
    assert settings.log_level == "INFO"
    assert settings.port == 8000
    assert settings.nvr_connect_timeout_sec == 5.0
    assert settings.markrover_api_base_url == ""
    assert settings.markrover_api_username == ""
    assert settings.markrover_api_password == ""
    assert settings.general_camera_model_path == ""
    assert settings.general_camera_class_names == ""
    assert settings.general_camera_conf_threshold == 0.25
    assert settings.ppe_conf_threshold == 0.25
    assert settings.pose_conf_threshold == 0.5
    assert settings.fall_conf_threshold == 0.3
    assert settings.thermal_ocr_min_score == 0.8


def test_settings_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("PORT", "9000")
    monkeypatch.setenv("MARKROVER_API_BASE_URL", "http://markrover.local")
    monkeypatch.setenv("MARKROVER_API_TIMEOUT_SEC", "10")
    monkeypatch.setenv("MARKROVER_API_USERNAME", "mkuser")
    monkeypatch.setenv("MARKROVER_API_PASSWORD", "mkpass")
    monkeypatch.setenv("GENERAL_CAMERA_MODEL_PATH", "/models/general_camera.onnx")
    monkeypatch.setenv("GENERAL_CAMERA_CLASS_NAMES", "forklift,person,truck")

    settings = Settings(_env_file=None)

    assert settings.app_env == "production"
    assert settings.port == 9000
    assert settings.markrover_api_base_url == "http://markrover.local"
    assert settings.markrover_api_timeout_sec == 10.0
    assert settings.markrover_api_username == "mkuser"
    assert settings.markrover_api_password == "mkpass"
    assert settings.general_camera_model_path == "/models/general_camera.onnx"
    assert settings.general_camera_class_names == "forklift,person,truck"


def test_confidence_settings_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GENERAL_CAMERA_CONF_THRESHOLD", "0.4")
    monkeypatch.setenv("PPE_CONF_THRESHOLD", "0.15")
    monkeypatch.setenv("POSE_CONF_THRESHOLD", "0.6")
    monkeypatch.setenv("FALL_CONF_THRESHOLD", "0.35")
    monkeypatch.setenv("THERMAL_OCR_MIN_SCORE", "0.9")

    settings = Settings(_env_file=None)

    assert settings.general_camera_conf_threshold == 0.4
    assert settings.ppe_conf_threshold == 0.15
    assert settings.pose_conf_threshold == 0.6
    assert settings.fall_conf_threshold == 0.35
    assert settings.thermal_ocr_min_score == 0.9


@pytest.mark.parametrize(
    "env_name",
    [
        "GENERAL_CAMERA_CONF_THRESHOLD",
        "PPE_CONF_THRESHOLD",
        "POSE_CONF_THRESHOLD",
        "FALL_CONF_THRESHOLD",
        "THERMAL_OCR_MIN_SCORE",
    ],
)
def test_confidence_settings_reject_out_of_range(
    monkeypatch: pytest.MonkeyPatch, env_name: str
) -> None:
    """신뢰도는 0~1 비율이라, 25(%)처럼 잘못 넣으면 조용히 탐지가 죽는 대신
    기동 시점에 에러가 나게 한다."""
    monkeypatch.setenv(env_name, "25")

    with pytest.raises(ValidationError):
        Settings(_env_file=None)
