"""`updated_at` 컬럼이 실제로 수정 시점마다 갱신되도록 설정돼 있는지 확인.

`Zone`/`ZoneEventType`/`ThresholdSetting`/`Camera`는 `updated_at` 컬럼과 그 목적을
설명하는 주석까지 있었지만(예: `ZoneEventType.updated_at`의 "is_active 토글 또는
warning_margin_px 변경 시점 추적용"), 실제로는 `server_default`만 있고 `onupdate`가
없어 INSERT 시점 값이 그대로 굳어 있었다. pipeline_config가 이 값들의 최댓값(워터마크)
으로 "설정이 바뀐 카메라만 다시 조립"할 계획이라 실제로 갱신되는 게 중요하다.

실제 UPDATE를 실행해 타임스탬프 전후를 비교하는 방식은 SQLite `CURRENT_TIMESTAMP`가
초 단위 해상도라 같은 초 안에 INSERT/UPDATE가 일어나면 값이 우연히 같아져 플레이키해질
수 있다 — 그래서 여기서는 컬럼 정의 자체에 `onupdate`가 설정돼 있는지(구조적 확인)만
검증한다.
"""

from app.db.models import Camera, ThresholdSetting, Zone, ZoneEventType


def test_camera_updated_at_has_onupdate() -> None:
    assert Camera.__table__.c.updated_at.onupdate is not None


def test_zone_updated_at_has_onupdate() -> None:
    assert Zone.__table__.c.updated_at.onupdate is not None


def test_zone_event_type_updated_at_has_onupdate() -> None:
    assert ZoneEventType.__table__.c.updated_at.onupdate is not None


def test_threshold_setting_updated_at_has_onupdate() -> None:
    assert ThresholdSetting.__table__.c.updated_at.onupdate is not None
