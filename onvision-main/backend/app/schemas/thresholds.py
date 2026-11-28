"""임계값 설정(`threshold_setting`) API 요청/응답 스키마."""

from decimal import Decimal

from pydantic import BaseModel, Field

from app.schemas.base import ORMModel, TimestampMixin


class ThresholdSettingCreate(BaseModel):
    """임계값 설정 신규 등록 요청(마크로버 API 수신값).

    camera_id, zone_id는 둘 다 필수다 - 임계값은 반드시 특정 카메라의 특정
    구역에 대해서만 설정할 수 있다(카메라 전체 적용이나 구역 미지정은 허용하지
    않는다).
    `min_threshold_value`/`max_threshold_value` 중 최소 하나는 값이 있어야 하고, 둘 다
    있으면 `min <= max`여야 한다 — DB의 `chk_threshold_setting_min_or_max_required`,
    `chk_threshold_setting_min_max_order`와 동일한 규칙을 서비스 계층에서 먼저 검증한다.
    zone_id가 가리키는 구역은 반드시 camera_id가 가리키는 카메라에 속해야 한다(정합성 검증).
    """

    camera_id: int = Field(description="적용 카메라(필수)")
    zone_id: int = Field(description="적용 구역/설비 영역(필수)")
    min_threshold_value: Decimal | None = Field(
        default=None,
        max_digits=10,
        decimal_places=2,
        description="하한 임계값(이 값 미만이면 경고). NULL이면 하한 미검사",
    )
    max_threshold_value: Decimal | None = Field(
        default=None,
        max_digits=10,
        decimal_places=2,
        description="상한 임계값(이 값 초과면 경고). NULL이면 상한 미검사",
    )
    unit: str = Field(max_length=20, description="단위(예: ℃)")
    is_active: bool = True


class ThresholdSettingRead(ORMModel, TimestampMixin):
    """임계값 설정 조회 응답."""

    threshold_id: int
    camera_id: int
    zone_id: int
    min_threshold_value: Decimal | None = Field(
        default=None,
        max_digits=10,
        decimal_places=2,
        description="하한 임계값(이 값 미만이면 경고). NULL이면 하한 미검사",
    )
    max_threshold_value: Decimal | None = Field(
        default=None,
        max_digits=10,
        decimal_places=2,
        description="상한 임계값(이 값 초과면 경고). NULL이면 상한 미검사",
    )
    unit: str
    is_active: bool
