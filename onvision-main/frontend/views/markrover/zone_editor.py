"""
구역 · RoI 설정 화면 (마크로버 관리자용).

- 등록된 구역은 전부 빨간색으로 표시됨
- 가상펜스(VIRTUAL_FENCE)에 경고 마진(warning_margin_px)이 설정되어 있으면,
  구역 경계로부터 그 마진만큼 바깥으로 확장한 영역이 주황색으로 함께 표시됨
  (그 안쪽 원본 구역은 계속 빨간색 그대로 - "구역 내부"와 "마진(WARNING)
  영역"을 시각적으로 구분하기 위함)
- 카메라 타입(GENERAL/THERMAL)에 따라 이 구역에 적용 가능한 감지기능
  목록이 다름 - 일반 카메라는 가상펜스, 열화상 카메라는 표면 이상고온만
- 열화상 카메라 + 표면 이상고온을 선택하면, 구역 등록 시 임계값(하한/상한
  온도)도 함께 입력받아 등록함(POST /api/thresholds, camera_id+zone_id 기준)
- 새 폴리곤 저장 시 2개 이상 그렸으면 에러, 지우기 버튼은 폼 쪽에 둠
- 구역 이름/감지기능 필수 입력, 저장하면 실제로 등록됨
- 등록된 구역 삭제는 이력 보존을 위한 soft delete(zone.is_active=False) 방식이라,
  화면에서는 목록에서 사라지지만 DB에서 완전히 지워지지는 않음
  (zone_id는 event.zone_id가 참조하므로, 실제 DB 하드 삭제 대신 이 방식을 씀)
- 폴리곤(위치·모양) 자체는 한번 등록하면 수정할 수 없음(다시 그려서 새로
  등록해야 함) - 다만 구역 이름/감지기능/마진/임계값 같은 "설정값"은 목록의
  "수정" 버튼으로 인라인 수정 가능함
"""

import os

import httpx
import streamlit as st
from PIL import Image, ImageDraw
from shapely.geometry import JOIN_STYLE, Polygon
from streamlit_drawable_canvas import st_canvas

from components.camera_preview import fetch_camera_snapshot

BACKEND_URL = os.environ.get("BACKEND_URL", "http://localhost:8000")

# 보호구 미착용/충돌위험/전도/문개폐는 특정 영역이 아니라 카메라 화면 전체를 보고
# 판단하는 기능이라 구역 설정 대상이 아님.
GENERAL_EVENT_TYPE_OPTIONS = {"가상펜스 침입": "VIRTUAL_FENCE"}
THERMAL_EVENT_TYPE_OPTIONS = {"표면 이상고온": "HIGH_TEMP"}

# warning_margin_px 입력이 의미 있는 유형
MARGIN_ELIGIBLE_EVENT_TYPE_CODES = {"VIRTUAL_FENCE"}

# 임계값(threshold) 입력이 의미 있는 유형
THRESHOLD_ELIGIBLE_EVENT_TYPE_CODES = {"HIGH_TEMP"}

CANVAS_WIDTH = 960

DEFAULT_COLOR = (255, 0, 0)  # 기본: 빨강
MARGIN_COLOR = (255, 140, 0)  # 경고 마진 영역: 주황


def render():
    st.header("구역 · RoI 설정", anchor=False)

    if "zone_editor_cameras" not in st.session_state:
        st.session_state["zone_editor_cameras"] = httpx.get(
            f"{BACKEND_URL}/api/cameras", timeout=5
        ).json()
    cameras = st.session_state["zone_editor_cameras"]

    if not cameras:
        st.info("등록된 카메라가 없습니다. 온브랜딩 관리자 화면에서 먼저 카메라를 등록하세요.")
        return

    if "canvas_key_version" not in st.session_state:
        st.session_state["canvas_key_version"] = 0
    if "zone_form_version" not in st.session_state:
        st.session_state["zone_form_version"] = 0
    if "zone_editing_id" not in st.session_state:
        st.session_state["zone_editing_id"] = None

    camera_options = {c["camera_name"]: c for c in cameras}
    selected_camera_name = st.selectbox("카메라 선택", list(camera_options.keys()))
    selected_camera = camera_options[selected_camera_name]
    selected_camera_id = selected_camera["camera_id"]

    # 카메라를 바꾸면(다른 카메라로 이동했다 돌아와도) 이전에 열려 있던 수정
    # 폼은 접어야 함 - 그대로 두면 엉뚱한 카메라 화면에 수정 폼이 남아 있게 됨.
    if st.session_state.get("zone_editing_camera_id") != selected_camera_id:
        st.session_state["zone_editing_id"] = None
        st.session_state["zone_editing_camera_id"] = selected_camera_id

    allowed_event_types = (
        GENERAL_EVENT_TYPE_OPTIONS
        if selected_camera["camera_type"] == "GENERAL"
        else THERMAL_EVENT_TYPE_OPTIONS
    )
    st.caption(
        f"이 카메라({selected_camera['camera_type']})에서 적용 가능한 기능: "
        f"{', '.join(allowed_event_types.keys())}"
    )

    st.divider()

    # 구역+매핑 데이터는 "카메라를 바꿨을 때"와 "등록/삭제/수정 성공 직후"에만
    # 다시 불러옴 - 캔버스에 점 찍는 것 같은 잦은 rerun에서는 API를 다시 안 부름
    zones_cache_key = f"zone_editor_zones_{selected_camera_id}"
    if zones_cache_key not in st.session_state:
        st.session_state[zones_cache_key] = _load_zones_with_mappings(selected_camera_id)
    zones_data = st.session_state[zones_cache_key]

    col_canvas, col_form = st.columns([2, 1], gap="small")

    with col_canvas:
        st.subheader("참고용 라이브 영상 (스냅샷)", anchor=False)

        snapshot = fetch_camera_snapshot(BACKEND_URL, selected_camera_id)
        if snapshot is None:
            base_img = Image.new(
                "RGB",
                (CANVAS_WIDTH, round(CANVAS_WIDTH * 9 / 16)),
                color=(60, 60, 60),
            )
            st.warning("카메라 스냅샷을 가져올 수 없어 회색 배경으로 대체합니다.")
        else:
            scale = CANVAS_WIDTH / selected_camera["screen_width"]
            canvas_height = round(selected_camera["screen_height"] * scale)
            base_img = snapshot.resize((CANVAS_WIDTH, canvas_height))

        display_width, display_height = base_img.size
        scale = display_width / selected_camera["screen_width"]

        draw = ImageDraw.Draw(base_img, "RGBA")

        for zone in zones_data:
            points = [(p["x"] * scale, p["y"] * scale) for p in zone["polygon_points"]]

            margin_px = zone.get("_warning_margin_px")
            if margin_px:
                # 마진 영역(주황)을 원본 구역보다 먼저 그려서, 원본이 그 위에
                # 겹쳐 보이게 함 - "구역 내부"와 "마진(WARNING) 영역"이 시각적으로
                # 구분됨. 확장 거리도 화면 축소 비율(scale)만큼 같이 줄여야 함.
                expanded = Polygon(points).buffer(margin_px * scale, join_style=JOIN_STYLE.mitre)
                draw.polygon(
                    list(expanded.exterior.coords),
                    outline=MARGIN_COLOR + (255,),
                    fill=MARGIN_COLOR + (60,),
                    width=2,
                )

            draw.polygon(
                points, outline=DEFAULT_COLOR + (255,), fill=DEFAULT_COLOR + (60,), width=3
            )

        canvas_key_version = st.session_state["canvas_key_version"]

        canvas_result = st_canvas(
            background_image=base_img,
            height=display_height,
            width=display_width,
            drawing_mode="polygon",
            stroke_width=2,
            stroke_color="#FF0000",
            fill_color="rgba(255, 0, 0, 0.2)",
            initial_drawing=st.session_state.get("canvas_initial_drawing"),
            display_toolbar=False,
            key=f"canvas_{selected_camera_id}_{canvas_key_version}",
        )

        st.caption(
            "좌클릭으로 점을 찍고, 우클릭으로 폴리곤을 완성하세요. "
            "한 번에 새 구역 1개만 그려서 저장할 수 있습니다. "
            "주황색 영역은 경고 마진(WARNING) 범위입니다."
        )

    form_version = st.session_state["zone_form_version"]

    with col_form:
        st.subheader("구역 설정", anchor=False)

        with st.container(border=True):
            with st.form(f"zone_form_{form_version}"):
                zone_name_input = st.text_input(
                    "구역 이름 *",
                    placeholder="예: 지게차 작업구역",
                    key=f"zone_name_input_field_{form_version}",
                )
                st.caption("* 필수 입력")

                # 카메라 타입(GENERAL/THERMAL)별로 적용 가능한 감지기능이 정확히
                # 1개뿐이라(가상펜스 또는 표면 이상고온), 선택 UI 없이 고정 적용함
                # - multiselect로 "선택 해제"가 가능하면 안 되는 값이라 이렇게 처리.
                selected_event_type_labels = list(allowed_event_types.keys())
                selected_codes = list(allowed_event_types.values())
                st.caption(
                    f"이 구역에 적용될 감지기능: **{selected_event_type_labels[0]}** "
                    "(카메라 타입에 따라 고정됨)"
                )

                margin_px = _render_margin_fields(selected_codes, form_version)
                min_temp, max_temp = _render_threshold_fields(selected_codes, form_version)

                submitted = st.form_submit_button("저장", type="primary", use_container_width=True)

        if st.button("그린 폴리곤 지우기", use_container_width=True):
            _clear_all_polygons()
            st.rerun()

        if submitted:
            path_objects = _get_path_objects(canvas_result)
            polygon_count = len(path_objects)

            if not zone_name_input or not zone_name_input.strip():
                st.error("구역 이름을 입력하세요.")
            elif "HIGH_TEMP" in selected_codes and max_temp is None:
                st.error("이상고온 임계값을 입력하세요.")
            elif polygon_count == 0:
                st.error("폴리곤을 하나 그려주세요. (좌클릭으로 점 찍고 우클릭으로 완성)")
            elif polygon_count > 1:
                st.error(
                    f"한 번에 구역 1개만 그려서 저장할 수 있습니다. "
                    f"(지금 {polygon_count}개 그려짐) "
                    "'그린 폴리곤 지우기'로 지우고 하나만 다시 그려주세요."
                )
            else:
                # 캔버스 표시 좌표(축소됨) -> 실제 화면 해상도 기준 좌표로 환산해서 저장
                raw_points = _path_to_points(path_objects[0])
                polygon_points = [
                    {"x": round(x / scale), "y": round(y / scale)} for x, y in raw_points
                ]
                _create_zone_with_mappings(
                    camera_id=selected_camera_id,
                    zone_name=zone_name_input.strip(),
                    polygon_points=polygon_points,
                    event_type_codes=selected_codes,
                    warning_margin_px=margin_px,
                    min_temp=min_temp,
                    max_temp=max_temp,
                )

    st.divider()

    st.subheader("등록된 구역 목록", anchor=False)
    st.caption(
        f"'{selected_camera_name}'에 등록된 구역만 표시됩니다. "
        "폴리곤(위치·모양)은 수정할 수 없고, 이름·마진·임계값만 "
        "'수정' 버튼으로 바꿀 수 있습니다."
    )

    event_code_to_label = {
        v: k for k, v in {**GENERAL_EVENT_TYPE_OPTIONS, **THERMAL_EVENT_TYPE_OPTIONS}.items()
    }

    editing_id = st.session_state["zone_editing_id"]

    is_thermal = selected_camera["camera_type"] == "THERMAL"
    fourth_column_label = "임계값(℃)" if is_thermal else "마진(px)"

    header = st.columns([2, 2, 1, 1, 1])
    labels = ["구역명", "적용 기능", fourth_column_label, "", ""]
    for col, label in zip(header, labels, strict=True):
        if label:
            col.markdown(f"**{label}**")
        else:
            col.write("")
    st.markdown("<hr style='margin:2px 0 10px 0;'>", unsafe_allow_html=True)

    for zone in zones_data:
        if editing_id == zone["zone_id"]:
            _render_zone_edit_row(zone, allowed_event_types, selected_camera_id)
            continue

        with st.container(border=True):
            cols = st.columns([2, 2, 1, 1, 1])
            cols[0].write(zone["zone_name"])
            cols[1].write(
                ", ".join(event_code_to_label.get(c, c) for c in zone["_mapped_codes"]) or "-"
            )
            if is_thermal:
                max_temp = zone.get("_max_threshold_value")
                cols[2].write(max_temp if max_temp is not None else "-")
            else:
                margin_px = zone.get("_warning_margin_px")
                cols[2].write(margin_px if margin_px else "-")
            if cols[3].button("수정", key=f"zone_edit_btn_{zone['zone_id']}"):
                st.session_state["zone_editing_id"] = zone["zone_id"]
                st.rerun()
            if cols[4].button("삭제", key=f"zone_delete_btn_{zone['zone_id']}"):
                _deactivate_zone(zone["zone_id"])
                st.session_state.pop(zones_cache_key, None)
                st.success(f"'{zone['zone_name']}' 구역이 삭제되었습니다.")
                st.rerun()


# ==================================================
# 폼 보조 위젯 (마진 / 임계값 입력란)
# ==================================================


def _render_margin_fields(
    selected_codes: list[str], key_suffix, existing: int | None = None
) -> int | None:
    """가상펜스가 선택되어 있을 때만 경고 마진(px) 입력란과 안내를 보여줌.

    existing이 주어지면(수정 폼) 기존 마진 값을 기본값으로 채움(없으면 30).
    """
    if not any(code in MARGIN_ELIGIBLE_EVENT_TYPE_CODES for code in selected_codes):
        return None

    margin_px = st.number_input(
        "경고 마진(px)",
        min_value=1,
        value=int(existing) if existing is not None else 30,
        key=f"zone_margin_field_{key_suffix}",
    )

    st.markdown(
        f"""
        <div style="background: rgba(150,150,150,0.08); border-radius: 8px;
                    padding: 10px 12px; margin: 8px 0;">
            <div style="font-size: 12px; color: gray; margin-bottom: 6px;">
                위험 등급은 위에서 입력한 경고 마진({margin_px}px) 기준으로
                매 감지마다 자동 판정됩니다. 값을 바꾸면 판정 기준도 바뀝니다.
            </div>
            <div style="font-size: 12px;">
                🟢 안전 — 구역 경계로부터 {margin_px}px보다 멀리 있음
            </div>
            <div style="font-size: 12px;">
                🟠 주의(WARNING) — 구역 경계로부터 {margin_px}px 이내
            </div>
            <div style="font-size: 12px;">🔴 위험(DANGER) — 구역 내부</div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    return margin_px


def _render_threshold_fields(
    selected_codes: list[str], key_suffix, existing: dict | None = None
) -> tuple[None, float | None]:
    """이상고온(HIGH_TEMP)이 선택되어 있을 때만 임계값(℃) 입력란을 보여줌.

    하한/상한을 따로 받지 않고 "임계값" 하나만 받아 max_threshold_value로
    등록함(이 값을 초과하면 이상고온으로 판정). existing이 주어지면(수정 폼)
    기존 임계값을 기본값으로 채움. 반환값의 첫 번째(하한)는 항상 None.
    """
    if not any(code in THRESHOLD_ELIGIBLE_EVENT_TYPE_CODES for code in selected_codes):
        return None, None

    existing = existing or {}
    existing_max = existing.get("max_threshold_value")
    max_temp = st.number_input(
        "임계값(℃) *",
        value=float(existing_max) if existing_max is not None else None,
        min_value=-20.0,
        max_value=150.0,
        key=f"zone_max_temp_field_{key_suffix}",
        step=1.0,
        help="이 온도를 초과하면 이상고온으로 판정됩니다. (-20℃ ~ 150℃)",
    )
    st.caption("* 필수 입력 · 입력 가능 범위: -20℃ ~ 150℃")
    return None, max_temp


# ==================================================
# 구역 설정값 수정(폴리곤 제외) - 이름/감지기능/마진/임계값
# ==================================================


def _render_zone_edit_row(zone: dict, allowed_event_types: dict, camera_id: int):
    with st.container(border=True):
        st.caption(f"'{zone['zone_name']}' 수정 (폴리곤 위치·모양은 변경할 수 없습니다)")

        with st.form(f"zone_edit_form_{zone['zone_id']}"):
            zone_name_input = st.text_input("구역 이름 *", value=zone["zone_name"])

            # 카메라 타입별로 적용 가능한 감지기능이 정확히 1개뿐이라 고정 적용함
            # (등록 폼과 동일한 이유 - multiselect로 해제 가능하면 안 되는 값).
            selected_codes = list(allowed_event_types.values())
            st.caption(
                f"이 구역에 적용된 감지기능: **{list(allowed_event_types.keys())[0]}** "
                "(카메라 타입에 따라 고정됨)"
            )

            margin_px = _render_margin_fields(
                selected_codes,
                f"edit_{zone['zone_id']}",
                existing=zone.get("_warning_margin_px"),
            )

            min_temp, max_temp = _render_threshold_fields(
                selected_codes,
                f"edit_{zone['zone_id']}",
                existing={
                    "min_threshold_value": zone.get("_min_threshold_value"),
                    "max_threshold_value": zone.get("_max_threshold_value"),
                },
            )

            col_save, col_cancel = st.columns(2)
            save = col_save.form_submit_button("저장", type="primary", use_container_width=True)
            cancel = col_cancel.form_submit_button("취소", use_container_width=True)

            if save:
                if not zone_name_input or not zone_name_input.strip():
                    st.error("구역 이름을 입력하세요.")
                elif "HIGH_TEMP" in selected_codes and max_temp is None:
                    st.error("이상고온 임계값을 입력하세요.")
                else:
                    _update_zone_settings(
                        zone=zone,
                        camera_id=camera_id,
                        zone_name=zone_name_input.strip(),
                        event_type_codes=selected_codes,
                        warning_margin_px=margin_px,
                        min_temp=min_temp,
                        max_temp=max_temp,
                    )
            if cancel:
                st.session_state["zone_editing_id"] = None
                st.rerun()


def _update_zone_settings(
    zone: dict,
    camera_id: int,
    zone_name: str,
    event_type_codes: list[str],
    warning_margin_px: int | None,
    min_temp: float | None,
    max_temp: float | None,
):
    """구역 이름/감지기능 매핑(마진 갱신 포함)/임계값을 갱신함(폴리곤은 건드리지 않음).

    event_type_codes는 카메라 타입에 따라 항상 고정된 값이라(가상펜스 또는
    표면 이상고온 중 하나), 매핑 자체는 이미 등록 시점에 만들어져 있으므로
    PATCH /api/zones/{zone_id}/event-types/{code}로 warning_margin_px만 갱신함
    (POST는 신규 등록 전용이라 이미 있는 매핑에 다시 쓰면 409가 남).
    """
    try:
        response = httpx.patch(
            f"{BACKEND_URL}/api/zones/{zone['zone_id']}",
            json={"zone_name": zone_name},
            timeout=5,
        )
        response.raise_for_status()
    except httpx.HTTPStatusError as e:
        st.error(f"구역 이름 수정 실패: {e.response.json().get('message', e.response.text)}")
        return
    except httpx.HTTPError as e:
        st.error(f"구역 이름 수정 실패: {e}")
        return

    for code in event_type_codes:
        margin = warning_margin_px if code in MARGIN_ELIGIBLE_EVENT_TYPE_CODES else None
        try:
            resp = httpx.patch(
                f"{BACKEND_URL}/api/zones/{zone['zone_id']}/event-types/{code}",
                json={"warning_margin_px": margin},
                timeout=5,
            )
            resp.raise_for_status()
        except httpx.HTTPStatusError as e:
            st.warning(
                f"'{code}' 기능 매핑 갱신 실패: {e.response.json().get('message', e.response.text)}"
            )
        except httpx.HTTPError as e:
            st.warning(f"'{code}' 기능 매핑 갱신 실패: {e}")

    if "HIGH_TEMP" in event_type_codes and max_temp is not None:
        _register_threshold(camera_id, zone["zone_id"], min_temp, max_temp)

    st.session_state["zone_editing_id"] = None
    st.session_state.pop(f"zone_editor_zones_{camera_id}", None)
    st.success(f"'{zone_name}' 구역 설정이 수정되었습니다.")
    st.rerun()


# ==================================================
# API 호출
# ==================================================


def _register_threshold(
    camera_id: int, zone_id: int, min_temp: float | None, max_temp: float | None
):
    """이상고온(HIGH_TEMP) 임계값을 등록함. 같은 camera_id+zone_id로 활성 임계값이
    이미 있으면 백엔드가 자동으로 예전 값을 비활성화하고 이번 값만 최신으로 남긴다
    (services.threshold.settings.create_threshold_setting의 superseded 처리).
    """
    try:
        response = httpx.post(
            f"{BACKEND_URL}/api/thresholds",
            json={
                "camera_id": camera_id,
                "zone_id": zone_id,
                "min_threshold_value": min_temp,
                "max_threshold_value": max_temp,
                "unit": "\u2103",  # ℃
                "is_active": True,
            },
            timeout=5,
        )
        response.raise_for_status()
    except httpx.HTTPStatusError as e:
        st.warning(f"임계값 등록 실패: {e.response.json().get('message', e.response.text)}")
    except httpx.HTTPError as e:
        st.warning(f"임계값 등록 실패: {e}")


def _create_zone_with_mappings(
    camera_id: int,
    zone_name: str,
    polygon_points: list[dict],
    event_type_codes: list[str],
    warning_margin_px: int | None,
    min_temp: float | None,
    max_temp: float | None,
):
    try:
        response = httpx.post(
            f"{BACKEND_URL}/api/zones",
            json={
                "camera_id": camera_id,
                "zone_name": zone_name,
                "polygon_points": polygon_points,
            },
            timeout=5,
        )
        response.raise_for_status()
        zone = response.json()
    except httpx.HTTPStatusError as e:
        st.error(f"구역 등록 실패: {e.response.json().get('message', e.response.text)}")
        return
    except httpx.HTTPError as e:
        st.error(f"구역 등록 실패: {e}")
        return

    for code in event_type_codes:
        margin = warning_margin_px if code in MARGIN_ELIGIBLE_EVENT_TYPE_CODES else None
        try:
            resp = httpx.post(
                f"{BACKEND_URL}/api/zones/{zone['zone_id']}/event-types",
                json={"event_type_code": code, "warning_margin_px": margin},
                timeout=5,
            )
            resp.raise_for_status()
        except httpx.HTTPStatusError as e:
            st.warning(
                f"'{code}' 기능 매핑 실패: {e.response.json().get('message', e.response.text)}"
            )
        except httpx.HTTPError as e:
            st.warning(f"'{code}' 기능 매핑 실패: {e}")

    if "HIGH_TEMP" in event_type_codes and max_temp is not None:
        _register_threshold(camera_id, zone["zone_id"], min_temp, max_temp)

    _clear_all_polygons()
    st.session_state.pop(f"zone_editor_zones_{camera_id}", None)
    st.session_state["zone_form_version"] += 1  # 폼 key를 바꿔서 완전히 새 위젯으로 리셋
    st.success(f"'{zone_name}' 구역이 등록되었습니다.")
    st.rerun()


def _deactivate_zone(zone_id: int):
    """실제로 완전 삭제하지 않고 is_active만 False로 바꿈(이력 보존을 위한 soft delete)."""
    try:
        response = httpx.patch(
            f"{BACKEND_URL}/api/zones/{zone_id}", json={"is_active": False}, timeout=5
        )
        response.raise_for_status()
    except httpx.HTTPStatusError as e:
        st.error(f"삭제 실패: {e.response.json().get('message', e.response.text)}")
    except httpx.HTTPError as e:
        st.error(f"삭제 실패: {e}")


def _load_zones_with_mappings(camera_id: int) -> list[dict]:
    """구역 목록 + 구역별 감지기능 매핑(+가상펜스 경고 마진 / 이상고온 임계값)을
    한 번에 불러옴."""
    try:
        response = httpx.get(
            f"{BACKEND_URL}/api/zones?camera_id={camera_id}&is_active=true", timeout=5
        )
        response.raise_for_status()
        zones = response.json()
    except httpx.HTTPError:
        return []

    thresholds_by_zone: dict[int, dict] = {}
    try:
        resp = httpx.get(
            f"{BACKEND_URL}/api/thresholds?camera_id={camera_id}&is_active=true", timeout=5
        )
        resp.raise_for_status()
        for t in resp.json():
            if t.get("zone_id") is not None:
                thresholds_by_zone[t["zone_id"]] = t
    except httpx.HTTPError:
        pass

    for zone in zones:
        try:
            resp = httpx.get(f"{BACKEND_URL}/api/zones/{zone['zone_id']}/event-types", timeout=5)
            resp.raise_for_status()
            mappings = resp.json()
            zone["_mapped_codes"] = [m["event_type_code"] for m in mappings]

            fence_mapping = next(
                (m for m in mappings if m["event_type_code"] in MARGIN_ELIGIBLE_EVENT_TYPE_CODES),
                None,
            )
            zone["_warning_margin_px"] = (
                fence_mapping["warning_margin_px"] if fence_mapping else None
            )
        except httpx.HTTPError:
            zone["_mapped_codes"] = []
            zone["_warning_margin_px"] = None

        threshold = thresholds_by_zone.get(zone["zone_id"])
        zone["_min_threshold_value"] = threshold["min_threshold_value"] if threshold else None
        zone["_max_threshold_value"] = threshold["max_threshold_value"] if threshold else None

    return zones


@st.cache_data(ttl=5)
def _fetch(url: str) -> list | None:
    try:
        response = httpx.get(url, timeout=5)
        response.raise_for_status()
        return response.json()
    except httpx.HTTPError:
        return None


# ==================================================
# 헬퍼
# ==================================================


def _get_path_objects(canvas_result) -> list:
    if canvas_result is None or canvas_result.json_data is None:
        return []
    objects = canvas_result.json_data.get("objects", [])
    return [obj for obj in objects if obj.get("type") == "path"]


def _path_to_points(path_obj: dict) -> list:
    points = []
    for command in path_obj.get("path", []):
        if command[0] in ("M", "L") and len(command) >= 3:
            points.append([command[1], command[2]])
    return points


def _clear_all_polygons():
    st.session_state["canvas_initial_drawing"] = {"version": "4.4.0", "objects": []}
    st.session_state["canvas_key_version"] += 1
