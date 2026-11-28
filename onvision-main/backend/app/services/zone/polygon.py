"""카메라별 다중 폴리곤(구역/RoI) 등록·조회·수정·삭제 서비스.

DB 설계상 구역은 사각형/다각형 구분 없이 `zone.polygon_points` 좌표 배열 하나로만
표현되며, 한 카메라에 여러 개의 구역을 등록할 수 있다. 가상펜스도 폴리곤 1개로
표현하고, 경고(WARNING) 판정 마진은 `zone_event_type.warning_margin_px`가 담당한다
(→ `app/services/zone/margin.py`).

이 모듈은 "폴리곤 그 자체"의 유효성과 저장만 책임진다. 어떤 감지기능(event_type)을
이 구역에 붙일지, 마진을 얼마로 둘지는 별도 모듈에서 다룬다.

좌표 저장 형식
--------------
`polygon_points`는 `[{"x": int, "y": int}, ...]` 형태의 JSON 배열이며, 배열의 순서가
곧 꼭짓점 순서다.좌표의 기준 해상도는 같은 행의 `screen_width`/`screen_height`이고,
비전 AI 엔진이 실제 프레임 해상도와 다를 때 이 값으로 스케일링한다.
"""

from collections.abc import Iterable, Sequence

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import BusinessRuleViolationError, ConflictError, NotFoundError
from app.core.logging import get_logger
from app.db.models import Camera, Zone
from app.schemas.geometry import Point

logger = get_logger(__name__)

#: 폴리곤을 이루는 최소 꼭짓점 수. DB의 `chk_zone_polygon_min_points` CHECK와 동일한 값이며,
#: 여기서 먼저 검증해 DB 오류 대신 업무 규칙 위반(422)으로 응답한다.
MIN_POLYGON_POINTS = 3

_Vertex = tuple[int, int]


# --- 폴리곤 유효성 검증 ----------------------------------------------------


def _to_vertices(points: Iterable[Point | dict[str, int]]) -> list[_Vertex]:
    """`Point` 또는 `{"x":..,"y":..}` dict 배열을 (x, y) 튜플 목록으로 정규화한다."""
    vertices: list[_Vertex] = []
    for point in points:
        if isinstance(point, Point):
            vertices.append((point.x, point.y))
            continue
        try:
            vertices.append((int(point["x"]), int(point["y"])))
        except (KeyError, TypeError, ValueError) as exc:
            raise BusinessRuleViolationError(
                "폴리곤 꼭짓점은 정수 x, y를 가진 객체여야 합니다."
            ) from exc
    return vertices


def _cross(origin: _Vertex, a: _Vertex, b: _Vertex) -> int:
    """(origin→a) × (origin→b) 외적. 부호로 좌/우회전(방향)을 판별한다."""
    return (a[0] - origin[0]) * (b[1] - origin[1]) - (a[1] - origin[1]) * (b[0] - origin[0])


def _orientation(a: _Vertex, b: _Vertex, c: _Vertex) -> int:
    value = _cross(a, b, c)
    return (value > 0) - (value < 0)


def _on_segment(a: _Vertex, b: _Vertex, p: _Vertex) -> bool:
    """a, b, p가 일직선이라는 전제 하에 p가 선분 a-b 위(양 끝점 포함)에 있는지 판정."""
    return min(a[0], b[0]) <= p[0] <= max(a[0], b[0]) and min(a[1], b[1]) <= p[1] <= max(a[1], b[1])


def _segments_intersect(a: _Vertex, b: _Vertex, c: _Vertex, d: _Vertex) -> bool:
    """선분 a-b와 c-d가 한 점이라도 공유하면 True(접촉·겹침 포함)."""
    o1 = _orientation(a, b, c)
    o2 = _orientation(a, b, d)
    o3 = _orientation(c, d, a)
    o4 = _orientation(c, d, b)
    if o1 != o2 and o3 != o4:
        return True
    return (
        (o1 == 0 and _on_segment(a, b, c))
        or (o2 == 0 and _on_segment(a, b, d))
        or (o3 == 0 and _on_segment(c, d, a))
        or (o4 == 0 and _on_segment(c, d, b))
    )


def _has_self_intersection(vertices: Sequence[_Vertex]) -> bool:
    """폴리곤의 변끼리 교차하는지(단순 다각형이 아닌지) 검사한다."""
    count = len(vertices)
    edges = [(vertices[i], vertices[(i + 1) % count]) for i in range(count)]
    for i in range(count):
        for j in range(i + 1, count):
            # 이웃한 변(끝점 공유)은 교차로 보지 않는다. j == count - 1 and i == 0은
            # 마지막 변과 첫 변이 이웃인 경우.
            if j == i + 1 or (i == 0 and j == count - 1):
                continue
            if _segments_intersect(*edges[i], *edges[j]):
                return True
    return False


def _doubled_area(vertices: Sequence[_Vertex]) -> int:
    """신발끈 공식으로 계산한 면적의 2배(부호 포함). 0이면 모든 점이 일직선."""
    total = 0
    for i, (x1, y1) in enumerate(vertices):
        x2, y2 = vertices[(i + 1) % len(vertices)]
        total += x1 * y2 - x2 * y1
    return total


def validate_polygon(
    points: Iterable[Point | dict[str, int]],
    screen_width: int,
    screen_height: int,
) -> list[dict[str, int]]:
    """폴리곤 좌표를 검증하고 DB 저장용 JSON 배열로 변환해 돌려준다.

    검증 규칙(위반 시 `BusinessRuleViolationError` → 422):

    1. 꼭짓점 3개 이상 (`MIN_POLYGON_POINTS`, DB CHECK와 동일)
    2. 동일한 좌표의 꼭짓점 중복 금지
    3. 모든 좌표가 기준 화면 범위 안 — 경계선 위(x == screen_width 등)는 허용한다.
       프론트엔드에서 화면 끝까지 드래그해 그린 폴리곤을 거부하지 않기 위함이며,
       픽셀 인덱스가 아니라 기하학적 점으로 다루기 때문이다.
    4. 자기교차 금지 — 변끼리 교차하면 "폴리곤 내부"가 모호해져 가상펜스 침입 판정
       (`vision_ai/pipelines/general_camera/intrusion.py`)이 성립하지 않는다.
    5. 면적 0 금지 — 모든 꼭짓점이 한 직선 위에 있는 경우.
    """
    vertices = _to_vertices(points)

    if len(vertices) < MIN_POLYGON_POINTS:
        raise BusinessRuleViolationError(
            f"폴리곤은 꼭짓점이 최소 {MIN_POLYGON_POINTS}개 이상이어야 합니다"
            f"(입력: {len(vertices)}개)."
        )

    if len(set(vertices)) != len(vertices):
        raise BusinessRuleViolationError("폴리곤에 동일한 좌표의 꼭짓점이 중복되어 있습니다.")

    for x, y in vertices:
        if not (0 <= x <= screen_width and 0 <= y <= screen_height):
            raise BusinessRuleViolationError(
                f"꼭짓점 ({x}, {y})이 기준 화면 크기"
                f"({screen_width}x{screen_height}) 범위를 벗어났습니다."
            )

    if _has_self_intersection(vertices):
        raise BusinessRuleViolationError("폴리곤의 변이 서로 교차합니다. 꼭짓점 순서를 확인하세요.")

    if _doubled_area(vertices) == 0:
        raise BusinessRuleViolationError("모든 꼭짓점이 한 직선 위에 있어 면적이 0인 폴리곤입니다.")

    return [{"x": x, "y": y} for x, y in vertices]


def load_polygon_points(zone: Zone) -> list[Point]:
    """저장된 `zone.polygon_points`(JSON)를 `Point` 목록으로 되돌린다."""
    raw = zone.polygon_points
    if not isinstance(raw, list):  # pragma: no cover - DB CHECK상 발생하지 않음
        raise BusinessRuleViolationError("polygon_points가 배열 형태가 아닙니다.")
    return [Point(x=int(item["x"]), y=int(item["y"])) for item in raw]


# --- 조회 -------------------------------------------------------------------


def get_zone(db: Session, zone_id: int) -> Zone:
    """구역 1건을 조회한다. 없으면 `NotFoundError`(404)."""
    zone = db.get(Zone, zone_id)
    if zone is None:
        raise NotFoundError(f"zone_id={zone_id} not found")
    return zone


def list_zones(
    db: Session,
    *,
    camera_id: int | None = None,
    is_active: bool | None = None,
) -> list[Zone]:
    """구역 목록을 조회한다. `camera_id`를 주면 해당 카메라의 구역만 반환한다."""
    stmt = select(Zone).order_by(Zone.zone_id)
    if camera_id is not None:
        stmt = stmt.where(Zone.camera_id == camera_id)
    if is_active is not None:
        stmt = stmt.where(Zone.is_active == is_active)
    return list(db.execute(stmt).scalars().all())


def _get_camera_or_404(db: Session, camera_id: int) -> Camera:
    camera = db.get(Camera, camera_id)
    if camera is None:
        raise NotFoundError(f"camera_id={camera_id} not found")
    return camera


# --- 등록/수정/삭제 ---------------------------------------------------------


def create_zone(
    db: Session,
    *,
    camera_id: int,
    zone_name: str,
    polygon_points: Iterable[Point | dict[str, int]],
    screen_width: int | None = None,
    screen_height: int | None = None,
    is_active: bool = True,
) -> Zone:
    """카메라에 구역(폴리곤)을 신규 등록한다."""
    camera = _get_camera_or_404(db, camera_id)
    width = screen_width if screen_width is not None else camera.screen_width
    height = screen_height if screen_height is not None else camera.screen_height
    _validate_screen_size(width, height)

    zone = Zone(
        camera_id=camera_id,
        zone_name=zone_name,
        polygon_points=validate_polygon(polygon_points, width, height),
        screen_width=width,
        screen_height=height,
        is_active=is_active,
    )
    db.add(zone)
    db.commit()
    db.refresh(zone)
    logger.info(
        "구역 생성: zone_id=%s, camera_id=%s, zone_name=%s", zone.zone_id, camera_id, zone_name
    )
    return zone


def update_zone(
    db: Session,
    zone_id: int,
    *,
    zone_name: str | None = None,
    polygon_points: Iterable[Point | dict[str, int]] | None = None,
    screen_width: int | None = None,
    screen_height: int | None = None,
    is_active: bool | None = None,
) -> Zone:
    """구역을 부분 수정한다. `None`으로 둔 항목은 기존 값을 유지한다."""
    zone = get_zone(db, zone_id)

    width = screen_width if screen_width is not None else zone.screen_width
    height = screen_height if screen_height is not None else zone.screen_height
    _validate_screen_size(width, height)

    points_to_check = polygon_points if polygon_points is not None else zone.polygon_points
    validated = validate_polygon(points_to_check, width, height)

    if zone_name is not None:
        zone.zone_name = zone_name
    zone.polygon_points = validated
    zone.screen_width = width
    zone.screen_height = height
    if is_active is not None:
        zone.is_active = is_active

    db.commit()
    db.refresh(zone)
    logger.info("구역 수정: zone_id=%s, zone_name=%s", zone.zone_id, zone.zone_name)
    return zone


def delete_zone(db: Session, zone_id: int) -> None:
    """구역을 삭제한다.

    매핑된 감지기능(`zone_event_type`)은 FK가 ON DELETE CASCADE라 함께 삭제되지만,
    이 구역에서 발생한 이벤트(`event`)나 임계값(`threshold_setting`)이 남아 있으면 FK
    제약으로 삭제가 거부된다. 이력을 지우지 않기 위한 의도된 동작이므로
    `ConflictError`(409)로 변환해 알린다. 이 경우 삭제 대신 `is_active=False`로
    비활성화하는 것이 정상적인 운영 절차다.
    """
    get_zone(db, zone_id)
    try:
        db.execute(delete(Zone).where(Zone.zone_id == zone_id))
        db.commit()
        logger.info("구역 삭제: zone_id=%s", zone_id)
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError(
            f"zone_id={zone_id}를 참조하는 이벤트/임계값이 있어 삭제할 수 없습니다. "
            "이력 보존이 필요하면 삭제 대신 is_active=false로 비활성화하세요."
        ) from exc


def _validate_screen_size(screen_width: int, screen_height: int) -> None:
    if screen_width <= 0 or screen_height <= 0:
        raise BusinessRuleViolationError(
            f"기준 화면 크기는 0보다 커야 합니다(입력: {screen_width}x{screen_height})."
        )
