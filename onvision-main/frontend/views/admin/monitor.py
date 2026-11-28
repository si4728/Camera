"""
조회 화면 (온브랜딩 관리자용).
- 임계값 조회: 실제 백엔드 API(app.api.thresholds) 연동. 마크로버가 보낸
  값을 그대로 보여주는 읽기 전용 화면(등록/수정 폼은 두지 않음 -
  값 자체는 마크로버가 POST /api/thresholds로 전송해 등록함).
  활성(is_active=True) 상태이면서, camera_id/zone_id가 둘 다 있는 것만
  표시함(카메라/구역 필수).
- 이벤트 이력 조회: 실제 백엔드 API(app.api.events) 연동. 이벤트 생성/갱신은
  비전 AI 파이프라인이 직접 처리하므로(HTTP API를 거치지 않음) 여기서는
  조회만 함.
"""

import os

import httpx
import streamlit as st

BACKEND_URL = os.environ.get("BACKEND_URL", "http://localhost:8000")

# app/services/event/event_types.py의 EVENT_TYPE_CODES와 동일한 9종.
EVENT_TYPE_LABELS = {
    "VIRTUAL_FENCE": "가상펜스 침입",
    "FALL_DOWN": "전도(쓰러짐)",
    "PPE_HELMET_MISSING": "안전모 미착용",
    "PPE_BELT_MISSING": "안전벨트 미착용",
    "PPE_HOOK_MISSING": "안전고리 미체결",
    "PPE_SHOES_MISSING": "안전화 미착용",
    "COLLISION_RISK": "충돌위험",
    "DOOR_OPEN": "문 개폐 확인",
    "HIGH_TEMP": "표면 이상고온",
}


def render():
    st.header("모니터링", anchor=False)

    tab_threshold, tab_events = st.tabs(["임계값 조회", "이벤트 이력"])

    with tab_threshold:
        _render_threshold_tab()

    with tab_events:
        _render_events_tab()


def _render_threshold_tab():
    st.caption(
        "마크로버 AX플랫폼에서 수신한 임계값 설정을 조회합니다. "
        "(이 화면에서는 수정 불가, 조회 전용, 활성 상태이면서 카메라·구역이 "
        "모두 지정된 것만 표시)"
    )

    thresholds = _fetch(f"{BACKEND_URL}/api/thresholds?is_active=true") or []
    # 카메라/구역 필수 - 지금은 백엔드가 둘 다 선택값이라 프론트에서 걸러냄
    thresholds = [t for t in thresholds if t["camera_id"] is not None and t["zone_id"] is not None]

    if not thresholds:
        st.caption("등록된 임계값 설정이 없습니다.")
        return

    cameras = {
        c["camera_id"]: c["camera_name"] for c in (_fetch(f"{BACKEND_URL}/api/cameras") or [])
    }
    zones = {z["zone_id"]: z["zone_name"] for z in (_fetch(f"{BACKEND_URL}/api/zones") or [])}

    st.dataframe(
        [
            {
                "카메라": cameras.get(t["camera_id"], f"ID={t['camera_id']}"),
                "구역": zones.get(t["zone_id"], f"ID={t['zone_id']}"),
                "하한": _format_value(t["min_threshold_value"], t["unit"]),
                "상한": _format_value(t["max_threshold_value"], t["unit"]),
            }
            for t in thresholds
        ],
        use_container_width=True,
        hide_index=True,
    )


def _render_events_tab():
    col1, col2, col3 = st.columns(3)
    with col1:
        status_filter = st.selectbox(
            "상태", ["전체", "ONGOING", "ENDED"], key="event_status_filter"
        )
    with col2:
        limit = st.number_input(
            "조회 개수", min_value=10, max_value=500, value=50, step=10, key="event_limit"
        )
    with col3:
        st.write("")
        st.write("")
        if st.button("조회", key="event_search_btn"):
            _fetch.clear()

    url = f"{BACKEND_URL}/api/events"
    if status_filter != "전체":
        url += f"?event_status={status_filter}"

    events = _fetch(url) or []
    events = events[: int(limit)]

    if not events:
        st.caption("조회된 이벤트가 없습니다.")
        return

    cameras = {
        c["camera_id"]: c["camera_name"] for c in (_fetch(f"{BACKEND_URL}/api/cameras") or [])
    }
    zones = {z["zone_id"]: z["zone_name"] for z in (_fetch(f"{BACKEND_URL}/api/zones") or [])}

    for event in events:
        event_type_name = EVENT_TYPE_LABELS.get(event["event_type_code"], event["event_type_code"])
        camera_name = cameras.get(event["camera_id"], f"ID={event['camera_id']}")

        risk_badge = ""
        if event["risk_level"] == "DANGER":
            risk_badge = " 🔴 DANGER"
        elif event["risk_level"] == "WARNING":
            risk_badge = " 🟠 WARNING"

        with st.expander(
            f"[{event['event_status']}] {event_type_name} - "
            f"{camera_name} - {event['started_at']}{risk_badge}"
        ):
            st.write(f"**시작**: {event['started_at']}")
            st.write(f"**마지막 감지**: {event['last_detected_at']}")
            st.write(f"**상태**: {event['ended_at'] or '진행중'}")
            if event["zone_id"] is not None:
                zone_name = zones.get(event["zone_id"], f"ID={event['zone_id']}")
                st.write(f"**구역**: {zone_name}")


def _format_value(value, unit: str) -> str:
    return f"{float(value):.2f}{unit}" if value is not None else "-"


@st.cache_data(ttl=5)
def _fetch(url: str) -> list | None:
    try:
        response = httpx.get(url, timeout=5)
        response.raise_for_status()
        return response.json()
    except httpx.HTTPError:
        return None
