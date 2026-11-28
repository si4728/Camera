"""
가상펜스(구역 침입) 판정 로직.

zone.polygon_points는 [{"x": int, "y": int}, ...] 형태로 저장됨
(app/services/zone/polygon.py 참고). 한 zone은 폴리곤 1개만 가지며,
여러 구역이 필요하면 zone을 여러 개 등록한다(DB 설계서 원칙).

위험 등급(WARNING/DANGER)은 고정 상수가 아니라, zone_event_type.warning_margin_px
(사용자가 프론트에서 구역·감지기능별로 지정하는 값)를 그대로 인자로 받아서 판정한다:
    - 박스가 폴리곤 내부(거리 0)면 DANGER
    - 거리가 warning_margin_px 이내면 WARNING
    - 그 밖이면 SAFE(결과 없음)
warning_margin_px가 None이면 WARNING 판정 없이 DANGER(내부 겹침)만 확인한다.
"""

from dataclasses import dataclass

from shapely.geometry import Polygon

from app.vision_ai.pipelines.general_camera.detector import TrackedObject


@dataclass
class IntrusionResult:
    track_id: int
    cls_name: str
    zone_id: int
    risk_level: str  # "WARNING" | "DANGER"
    xyxy: list[float]
    #: 이 객체를 탐지한 모델의 신뢰도(0~1). 마크로버 이벤트의 OBJECTS[].CONFIDENCE로
    #: 나가며, event_object_position.confidence_score에 기록된다.
    conf: float


class IntrusionDetector:
    """카메라 하나에 등록된 zone 하나에 대해 침입 여부를 판정."""

    def __init__(self, target_classes: list[str] | None = None):
        """target_classes: 판정 대상 클래스 이름들(예: ["person"]). None이면 전부 대상."""
        self.target_classes = target_classes

    @staticmethod
    def _box_to_polygon(xyxy: list[float]) -> Polygon:
        x1, y1, x2, y2 = xyxy
        return Polygon([(x1, y1), (x2, y1), (x2, y2), (x1, y2)])

    @staticmethod
    def _zone_polygon(polygon_points: list[dict]) -> Polygon:
        """[{"x":.., "y":..}, ...] 형태를 shapely Polygon으로 변환.

        polygon_points는 app/services/zone/polygon.py의 validate_polygon()이
        구역 생성/수정 시점에 이미 검증(최소 3점, 자기교차 없음 등)해서 저장한
        값이므로, 여기서 다시 예외를 방어하지 않음.
        """
        coords = [(p["x"], p["y"]) for p in polygon_points]
        return Polygon(coords)

    def check(
        self,
        tracks: list[TrackedObject],
        zone_id: int,
        polygon_points: list[dict],
        screen_width: int,
        screen_height: int,
        warning_margin_px: int | None = None,
    ) -> list[IntrusionResult]:
        """
        tracks 중 이 zone(polygon_points)에 침입/근접한 것들을 찾아 반환.

        polygon_points: zone.polygon_points 그대로([{"x":.., "y":..}, ...], 픽셀 좌표).
        screen_width/height: tracks의 정규화(0~1) 좌표를 폴리곤과 같은 픽셀 좌표계로
                              환산해 거리를 재기 위해 필요함(zone.screen_width/height).
        warning_margin_px: zone_event_type.warning_margin_px 그대로. None이면 WARNING
                            판정 생략(DANGER만 확인).
        """
        zone_polygon = self._zone_polygon(polygon_points)
        results: list[IntrusionResult] = []

        for t in tracks:
            if self.target_classes is not None and t.cls_name not in self.target_classes:
                continue

            x1, y1, x2, y2 = t.xyxy
            pixel_xyxy = [
                x1 * screen_width,
                y1 * screen_height,
                x2 * screen_width,
                y2 * screen_height,
            ]

            bbox_poly = self._box_to_polygon(pixel_xyxy)
            distance = zone_polygon.distance(bbox_poly)  # 겹치면 0

            if distance <= 0:
                risk_level = "DANGER"
            elif warning_margin_px is not None and distance <= warning_margin_px:
                risk_level = "WARNING"
            else:
                continue  # SAFE, 결과 없음

            results.append(
                IntrusionResult(
                    track_id=t.track_id,
                    cls_name=t.cls_name,
                    zone_id=zone_id,
                    risk_level=risk_level,
                    xyxy=t.xyxy,
                    conf=t.conf,
                )
            )

        return results
