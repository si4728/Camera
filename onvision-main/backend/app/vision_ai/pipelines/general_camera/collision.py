"""
작업자-지게차 등 객체 간 충돌위험 판정 로직.

detector.py가 만든 추적 결과(현재 위치 + Kalman filter 예측 위치, pred_seconds
기본 3초 뒤)를 받아서, 예측 위치 기준 박스가 겹치는지로 충돌위험을 조기에 판정함.

단, 박스가 겹친다고 해서 곧바로 충돌위험은 아니다 - 지게차에 탑승한 운전자는
지게차와 항상 겹쳐 있고 함께 이동하므로, 겹침만 보면 운행 내내 충돌위험이
발생한다. 그래서 "서로 가까워지고 있는지"(현재 중심 거리 대비 예측 중심 거리가
줄어드는지)를 함께 확인한다:
    - 함께 이동하는 관계(탑승자)  -> 상대 거리가 유지됨 -> 위험 아님
    - 서로 접근하는 관계(보행자)  -> 상대 거리가 줄어듦 -> 충돌위험

"박스가 포함 관계인지"로 탑승자를 걸러내지 않는 이유: 2D 영상에는 깊이 정보가
없어서 "지게차에 탑승한 사람"과 "지게차 바로 앞에 선 사람"이 화면상 똑같이
포함 관계로 보인다. 후자는 가장 위험한 상황이므로 포함 관계를 제외 조건으로
쓰면 정작 필요한 경보를 놓치게 된다.
"""

from dataclasses import dataclass

from app.vision_ai.pipelines.general_camera.detector import TrackedObject

#: 접근 판정 기본 임계값. 실제 값은 manager.py가 설정(.env의
#: COLLISION_APPROACH_RATIO)에서 읽어 CollisionDetector에 주입하며, 이 상수는
#: 주입값이 없을 때의 기본값이다.
DEFAULT_APPROACH_RATIO = 0.9


@dataclass
class CollisionResult:
    object_a: tuple[int, str]  # (track_id, cls_name)
    object_b: tuple[int, str]
    xyxy_a: list[float]
    xyxy_b: list[float]
    #: 각 객체를 탐지한 모델의 신뢰도(0~1). 충돌위험은 객체 2개가 한 이벤트를
    #: 이루므로(이벤트당 감지 슬롯 2건) 신뢰도도 객체별로 따로 들고 있어야 한다 -
    #: 마크로버 이벤트의 OBJECTS[]가 원소별로 CONFIDENCE를 갖기 때문이다.
    conf_a: float
    conf_b: float


def boxes_overlap(box_a: list[float], box_b: list[float]) -> bool:
    ax1, ay1, ax2, ay2 = box_a
    bx1, by1, bx2, by2 = box_b

    if ax2 <= bx1 or bx2 <= ax1:
        return False
    if ay2 <= by1 or by2 <= ay1:
        return False
    return True


def _center(xyxy: list[float]) -> tuple[float, float]:
    x1, y1, x2, y2 = xyxy
    return (x1 + x2) / 2, (y1 + y2) / 2


def _center_distance(box_a: list[float], box_b: list[float]) -> float:
    ax, ay = _center(box_a)
    bx, by = _center(box_b)
    return ((ax - bx) ** 2 + (ay - by) ** 2) ** 0.5


class CollisionDetector:
    """두 클래스(예: person, forklift) 간 충돌위험을 예측 위치 기준으로 판정."""

    def __init__(self, approach_ratio: float = DEFAULT_APPROACH_RATIO):
        """approach_ratio: 예측 중심 거리가 현재 중심 거리의 이 비율 미만으로
        줄어들어야 "접근 중"으로 본다(.env의 COLLISION_APPROACH_RATIO).

        추적 좌표에는 미세한 흔들림이 있어 거리가 조금씩 변하므로, 의미 있는
        수준으로 가까워질 때만 인정한다. 탑승자가 차 위에서 몸을 움직여 생기는
        오차도 이 여유로 흡수된다 - 값을 낮출수록 더 확실히 접근해야 감지되고
        (오탐 감소, 놓침 증가), 높일수록 민감해진다.
        """
        self.approach_ratio = approach_ratio

    def is_approaching(self, a: TrackedObject, b: TrackedObject) -> bool:
        """두 객체가 서로 가까워지고 있는지(현재 거리 대비 예측 거리가 줄어드는지).

        지게차에 탑승한 운전자처럼 함께 이동하는 관계는 상대 거리가 그대로라
        False가 되어 충돌위험에서 제외된다. 한쪽만 움직여 접근하는 경우(정지한
        사람에게 지게차가 다가오는 상황 등)도 상대 거리가 줄어들므로 정상적으로
        True가 된다.
        """
        current_distance = _center_distance(a.xyxy, b.xyxy)
        future_distance = _center_distance(a.predicted_xyxy, b.predicted_xyxy)
        return future_distance < current_distance * self.approach_ratio

    def check(
        self, tracks_a: list[TrackedObject], tracks_b: list[TrackedObject]
    ) -> list[CollisionResult]:
        """
        tracks_a, tracks_b: 각각 detector.get_tracks_with_prediction()의 결과.
        (predicted_xyxy가 채워져 있어야 함)

        같은 클래스끼리 비교하는 경우(tracks_a is tracks_b 관계, 예: 사람-사람)에도
        자기 자신과의 비교 및 (A,B)/(B,A) 중복을 피하도록 처리함.

        예측 위치가 겹치더라도 서로 접근 중이 아니면(탑승자처럼 함께 이동하는
        관계) 충돌위험으로 보지 않는다 - 모듈 docstring 참고.
        """
        results: list[CollisionResult] = []
        same_list = tracks_a is tracks_b

        for i, a in enumerate(tracks_a):
            if a.predicted_xyxy is None:
                continue

            for j, b in enumerate(tracks_b):
                if same_list and j <= i:
                    continue

                if b.predicted_xyxy is None:
                    continue

                if a.track_id == b.track_id and a.cls_name == b.cls_name:
                    continue  # 완전히 같은 객체는 비교하지 않음

                if not boxes_overlap(a.predicted_xyxy, b.predicted_xyxy):
                    continue

                if not self.is_approaching(a, b):
                    continue  # 함께 이동 중(예: 지게차 탑승자) - 충돌위험 아님

                results.append(
                    CollisionResult(
                        object_a=(a.track_id, a.cls_name),
                        object_b=(b.track_id, b.cls_name),
                        xyxy_a=a.xyxy,
                        xyxy_b=b.xyxy,
                        conf_a=a.conf,
                        conf_b=b.conf,
                    )
                )

        return results
